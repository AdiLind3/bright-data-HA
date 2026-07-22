# -*- coding: utf-8 -*-
"""The async crawl orchestrator (PRD sections 5/7/8).

``run`` is the public entry point: it drives a bounded pool of worker coroutines over an
``asyncio.Queue`` of ``(normalized_url, depth)`` pairs, starting from the seed. Each worker
fetches through the injected ``fetch`` (via the one retry policy in ``fetch_with_retry``),
saves successful results through ``process``, and enqueues same-domain HTML links -- deduped
by the single ``normalize`` key against ``state.visited``.

Design rules honored here (CLAUDE.md sections 1/6):
- One dedup key (``normalize``) and one retry policy (``fetch_with_retry``); neither is
  reimplemented.
- The visited check-and-add is fully synchronous -- no ``await`` between the membership test
  and the ``add`` -- so concurrent workers never enqueue the same target twice.
- No blocking IO in a coroutine: the only sleeps are ``asyncio.sleep`` (injectable seam);
  ``process`` and the store already offload their own blocking work.
- Every ``queue.get()`` is matched by a ``task_done()`` in a ``finally``; the run terminates
  via ``queue.join()`` then cancels the (now idle) workers.
"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

from crawler.fetcher import fetch_with_retry
from crawler.llm_fallback import LLM_BATCH_SIZE, classify_other_batch, relabel_and_reextract
from crawler.models import ManifestRecord
from crawler.processors import process
from crawler.state import State
from crawler.urls import normalize, same_domain

logger = logging.getLogger(__name__)


async def run(
    seed: str,
    fetch,
    *,
    out_dir: Path,
    store=None,
    state: State | None = None,  # inject/observe; default -> a fresh State()
    workers: int = 5,
    max_depth: int = 3,
    max_content_bytes: int = 50 * 1024 * 1024,
    llm_client=None,
    sleep=asyncio.sleep,  # seam; forwarded to fetch_with_retry so tests stay fast
) -> list[ManifestRecord]:
    """Crawl ``seed`` and its same-domain descendants, returning the collected records.

    Spawns ``workers`` coroutines over a shared queue, bounded by ``max_depth``. Successful
    fetches are saved via ``process`` and their HTML links enqueued; failed fetches are
    recorded as ``status="failed"`` and never saved. Terminates when the queue drains.
    """
    state = state if state is not None else State()
    records: list[ManifestRecord] = []
    records_by_url: dict[str, ManifestRecord] = {}

    nseed = normalize(seed)
    state.visited.add(nseed)  # seed is visited before any worker runs

    queue: asyncio.Queue = asyncio.Queue()
    queue.put_nowait((nseed, 0))

    worker_tasks = [
        asyncio.create_task(
            _worker(
                queue,
                fetch,
                state,
                records,
                records_by_url,
                seed=seed,
                out_dir=out_dir,
                store=store,
                max_depth=max_depth,
                max_content_bytes=max_content_bytes,
                sleep=sleep,
            )
        )
        for _ in range(workers)
    ]

    # Block until every enqueued URL has been processed, then retire the idle workers.
    await queue.join()
    for task in worker_tasks:
        task.cancel()
    await asyncio.gather(*worker_tasks, return_exceptions=True)

    # Optional end-of-run LLM pass over the `other` pile. Single-threaded on purpose: it runs
    # only after all workers are done, so there is no concurrency to guard here.
    if llm_client is not None:
        await _drain_other_bucket(state, records_by_url, out_dir, llm_client)

    logger.info("crawl finished: %d records (%d saved)", len(records), len(records_by_url))
    return records


async def _worker(
    queue: asyncio.Queue,
    fetch,
    state: State,
    records: list[ManifestRecord],
    records_by_url: dict[str, ManifestRecord],
    *,
    seed: str,
    out_dir: Path,
    store,
    max_depth: int,
    max_content_bytes: int,
    sleep,
) -> None:
    """Consume ``(url, depth)`` pairs until cancelled. One bad URL never kills the run.

    ``queue.get()`` blocks once the queue drains; that is fine because ``run`` cancels the
    workers after ``queue.join()``. The ``CancelledError`` raised by that cancel is a
    ``BaseException`` in 3.13, so it propagates past the broad ``except Exception`` guard.
    """
    while True:
        url, depth = await queue.get()
        try:
            # Write-through mirror: record the dequeued URL as 'pending' (AFTER the synchronous
            # visited-add that enqueued it -- never before). `url` is already the normalized key.
            if store is not None:
                await store.upsert_pending(url, url, depth)

            # Honor global 429 back-pressure BEFORE fetching: a 429 seen by any worker
            # pauses all of them until the shared deadline passes. Re-check in a loop --
            # another worker's 429 can extend the deadline again while this one sleeps.
            while True:
                now = time.monotonic()
                if state.pause_until <= now:
                    break
                await sleep(state.pause_until - now)

            result = await fetch_with_retry(url, fetch, state, sleep=sleep)

            if result.ok:
                record = await process(result, out_dir, state, max_content_bytes=max_content_bytes)
                records.append(record)
                records_by_url[record.normalized_url] = record
                if store is not None:
                    if record.status == "failed":
                        await store.mark_failed(record)
                    else:
                        await store.mark_saved(record)
                if record.type == "html":
                    _enqueue_links(record, depth, seed, queue, state, max_depth=max_depth)
                logger.debug("crawled %s -> %s", record.normalized_url, record.type)
            else:
                failed = _failed_record(url, result)
                records.append(failed)
                if store is not None:
                    await store.mark_failed(failed)
                logger.info("fetch failed for %s: %s", failed.normalized_url, result.reason)
        except Exception:
            # Resilience (A10): a single failing URL is logged and skipped; the run goes on.
            logger.exception("worker error on %s", url)
        finally:
            queue.task_done()


def _enqueue_links(record, depth, seed, queue, state, *, max_depth) -> None:
    """Enqueue this HTML record's same-domain, not-yet-seen links. FULLY SYNCHRONOUS.

    There is deliberately no ``await`` anywhere between the ``in state.visited`` check and the
    ``state.visited.add`` -- that atomicity is what makes dedup correct under concurrency.
    Links are resolved against the page URL through the single ``normalize`` dedup key.
    """
    for href in (record.links or []):
        nurl = normalize(href, base=record.url)  # the ONE dedup key
        if not same_domain(nurl, seed):
            continue  # A2: exact-host boundary
        if depth + 1 > max_depth:
            continue  # A1: depth bound (seed is depth 0)
        if nurl in state.visited:
            continue  # A3: already seen
        state.visited.add(nurl)  # check-and-add: no await between the line above and here
        queue.put_nowait((nurl, depth + 1))


def _failed_record(url: str, result) -> ManifestRecord:
    """A ManifestRecord marking a fetch that never succeeded. Not saved; ``process`` not run.

    Carries the fetcher's reason and HTTP status in metadata so a failed row is diagnosable.
    """
    return ManifestRecord(
        url=url,
        normalized_url=normalize(url),
        type="other",
        path="",
        status="failed",
        content_type="",
        size_bytes=0,
        metadata={"reason": result.reason, "http_status": result.status},
        links=None,
    )


async def _drain_other_bucket(state, records_by_url, out_dir, llm_client) -> None:
    """Run the batched LLM classifier over ``state.pending_other`` and relabel in place.

    Processes descriptors in chunks of ``LLM_BATCH_SIZE``; each batch is one client call.
    Fully graceful -- ``classify_other_batch`` degrades to ``{}`` on any failure, so this
    loop can only improve labels, never corrupt the crawl.
    """
    pending = state.pending_other
    for start in range(0, len(pending), LLM_BATCH_SIZE):
        batch = pending[start:start + LLM_BATCH_SIZE]
        labels = await classify_other_batch(batch, llm_client)
        if labels:
            await relabel_and_reextract(labels, records_by_url, out_dir, state)
