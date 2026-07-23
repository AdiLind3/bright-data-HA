# -*- coding: utf-8 -*-
"""Tests for crawler.crawler.run — the async crawl orchestration (PRD sections 5/7/8).

Written test-first from the approved R4 plan and acceptance rows A1-A10. These are
integration-style unit tests: the crawler is driven through the injected black-box
``fetch`` (crawler.mock_api.MockEndpoint) with ``store=None`` and a per-test ``tmp_path``
out_dir, so there is no network and no real disk pollution.

Async-test mechanism matches the rest of the suite: pyproject sets
``asyncio_mode = "auto"``, so a bare ``async def test_*`` is awaited by pytest-asyncio.
We never inject a fake clock into ``run`` (its public signature has no sleep seam); the
one 429 test therefore incurs a single real back-off sleep and is bounded by
``asyncio.wait_for`` — see the flag in that test's docstring.

Observation strategy: we wrap ``endpoint.fetch`` in ``recording_fetch`` so every URL the
crawler actually fetches is captured in ``.calls``. That is how "off-domain is never
fetched", "a duplicate is fetched once", and "a non-HTML page enqueues nothing" become
direct, unambiguous assertions rather than inferences from the returned records.

RED expectation: ``crawler.crawler`` does not exist yet, so every test here fails at import
with ModuleNotFoundError — the intended failing state before implementation.
"""

import asyncio

import pytest

from crawler.crawler import run
from crawler.mock_api import MockEndpoint
from crawler.models import ManifestRecord
from crawler.state import State
from crawler.urls import normalize, same_domain


# ---------------------------------------------------------------------------
# Test doubles / helpers
# ---------------------------------------------------------------------------

# One host for every in-domain page; a second host for the off-domain case.
HOST = "http://site.test"
OTHER_HOST = "http://other.test"


def html_page(*hrefs: str) -> bytes:
    """A minimal but genuine HTML document linking each href once.

    Leads with ``<!doctype html>`` so classification lands on ``html`` regardless of the
    Content-Type the mock reports, and carries a <title> so the processor has metadata.
    """
    anchors = "".join(f'<a href="{href}">link</a>' for href in hrefs)
    return (
        b"<!doctype html><html><head><title>page</title></head>"
        b"<body>" + anchors.encode("utf-8") + b"</body></html>"
    )


def recording_fetch(endpoint: MockEndpoint):
    """Wrap ``endpoint.fetch`` so every fetched URL is recorded, then delegate.

    The crawler depends only on a duck-typed ``async fetch(url) -> envelope`` (Dependency
    Inversion), so this transparent wrapper is swap-in identical to the mock while giving
    the test a precise fetch log. ``.calls`` is the ordered list of URLs the crawler asked
    for; ``.count(url)`` answers "fetched exactly once?".
    """
    calls: list[str] = []

    async def _fetch(url: str) -> dict:
        calls.append(url)
        return await endpoint.fetch(url)

    _fetch.calls = calls
    return _fetch


def saved_norms(records) -> set[str]:
    """The set of normalized URLs that were successfully saved."""
    return {r.normalized_url for r in records if r.status == "saved"}


def records_for(records, url: str) -> list:
    """Every record whose normalized_url matches ``normalize(url)`` (saved or failed)."""
    target = normalize(url)
    return [r for r in records if r.normalized_url == target]


# A generous ceiling so a genuine hang (missing task_done / unbalanced join) fails the test
# instead of blocking the suite. Well above any real work these tiny graphs require.
RUN_TIMEOUT = 15.0


async def crawl(endpoint, seed, out_dir, **kwargs):
    """Run the crawler under a watchdog timeout and return (records, fetch_calls).

    Bounding every crawl with ``asyncio.wait_for`` means a termination bug surfaces as a
    ``TimeoutError`` (a red test) rather than a frozen run.
    """
    fetch = recording_fetch(endpoint)
    records = await asyncio.wait_for(
        run(seed, fetch, out_dir=out_dir, **kwargs), timeout=RUN_TIMEOUT
    )
    return records, fetch.calls


# ---------------------------------------------------------------------------
# 1 — Seed fetched and same-host HTML links followed (A1)
# ---------------------------------------------------------------------------


async def test_seed_and_html_links_are_followed(tmp_path):
    seed = f"{HOST}/index.html"
    page1 = f"{HOST}/page1.html"
    page2 = f"{HOST}/page2.html"

    endpoint = MockEndpoint()
    endpoint.add(seed, "text/html", html_page(page1, page2))
    endpoint.add(page1, "text/html", html_page())
    endpoint.add(page2, "text/html", html_page())

    records, calls = await crawl(endpoint, seed, tmp_path)

    saved = saved_norms(records)
    assert normalize(seed) in saved
    assert normalize(page1) in saved
    assert normalize(page2) in saved
    # Each in-domain page fetched exactly once.
    assert calls.count(seed) == 1
    assert calls.count(page1) == 1
    assert calls.count(page2) == 1


# ---------------------------------------------------------------------------
# 2 — Stay on the seed's domain; off-host links are never fetched (A2)
# ---------------------------------------------------------------------------


async def test_off_domain_link_is_never_fetched(tmp_path):
    seed = f"{HOST}/index.html"
    off = f"{OTHER_HOST}/secret.html"
    stay = f"{HOST}/inside.html"

    endpoint = MockEndpoint()
    endpoint.add(seed, "text/html", html_page(off, stay))
    endpoint.add(stay, "text/html", html_page())
    # Deliberately register the off-host page too: proving it is skipped by *policy*,
    # not merely because it would 404.
    endpoint.add(off, "text/html", html_page())

    records, calls = await crawl(endpoint, seed, tmp_path)

    assert not same_domain(off, seed)  # precondition for the test's meaning
    assert off not in calls
    assert normalize(off) not in {r.normalized_url for r in records}
    # The same-host neighbour is still crawled.
    assert normalize(stay) in saved_norms(records)


# ---------------------------------------------------------------------------
# 3 — A link repeated / aliased N times is fetched exactly once (A3/A4)
# ---------------------------------------------------------------------------


async def test_duplicate_and_aliased_links_fetched_once(tmp_path):
    seed = f"{HOST}/index.html"
    page1 = f"{HOST}/page1"

    endpoint = MockEndpoint()
    # page1 linked three times, one of them with a fragment that normalizes equal.
    endpoint.add(seed, "text/html", html_page(page1, page1 + "#frag", page1))
    endpoint.add(page1, "text/html", html_page())

    records, calls = await crawl(endpoint, seed, tmp_path)

    assert calls.count(page1) == 1
    assert len(records_for(records, page1)) == 1


# ---------------------------------------------------------------------------
# 4 — Depth bound: max_depth=1 keeps seed + direct links, drops grandchildren (A1)
# ---------------------------------------------------------------------------


async def test_max_depth_one_excludes_grandchildren(tmp_path):
    seed = f"{HOST}/seed.html"  # depth 0
    a = f"{HOST}/a.html"        # depth 1 — a direct link, fetched
    b = f"{HOST}/b.html"        # depth 2 — a grandchild, NOT fetched
    c = f"{HOST}/c.html"        # depth 3 — never reached

    endpoint = MockEndpoint()
    endpoint.add(seed, "text/html", html_page(a))
    endpoint.add(a, "text/html", html_page(b))
    endpoint.add(b, "text/html", html_page(c))
    endpoint.add(c, "text/html", html_page())

    records, calls = await crawl(endpoint, seed, tmp_path, max_depth=1)

    saved = saved_norms(records)
    assert normalize(seed) in saved
    assert normalize(a) in saved
    assert normalize(b) not in saved
    assert b not in calls
    assert c not in calls


# ---------------------------------------------------------------------------
# 5 — A failed fetch is not saved and does not stop the run (A6/A10)
# ---------------------------------------------------------------------------


async def test_failed_fetch_not_saved_run_continues(tmp_path):
    seed = f"{HOST}/index.html"
    good = f"{HOST}/good.html"
    missing = f"{HOST}/missing.html"  # never registered -> mock returns 404

    endpoint = MockEndpoint()
    endpoint.add(seed, "text/html", html_page(good, missing))
    endpoint.add(good, "text/html", html_page())

    # Must return normally (no raise) despite the 404 child.
    records, _calls = await crawl(endpoint, seed, tmp_path)

    # The 404 URL is never saved: either absent, or present only as a failed record.
    assert normalize(missing) not in saved_norms(records)
    assert all(r.status != "saved" for r in records_for(records, missing))
    # The good sibling is still crawled and saved.
    assert normalize(good) in saved_norms(records)
    assert normalize(seed) in saved_norms(records)


# ---------------------------------------------------------------------------
# 6 — A 429 advances the global pause and the URL is eventually fetched (A7)
# ---------------------------------------------------------------------------


async def test_429_advances_global_pause_and_page_saved(tmp_path):
    # The seed returns 429 once, then 200 with content. fetch_with_retry advances the
    # shared State.pause_until on the 429 and retries to success, so the page still saves.
    #
    # FLAG: run() exposes no sleep seam (its public signature is fixed by the R4 plan), so
    # the fetcher performs one *real* back-off sleep here (~2s, uncapped by a fake clock).
    # We bound it with RUN_TIMEOUT and keep the graph to a single page to stay fast. If the
    # implementer wants this instant, run() would need an injectable sleep forwarded to
    # fetch_with_retry -- raised for a decision rather than coded around.
    seed = f"{HOST}/index.html"

    endpoint = MockEndpoint()
    endpoint.add(seed, "text/html", html_page())
    endpoint.script_failures(seed, [429, 200])

    # We must inspect State after the run, so we build it and pass it in. This assumes run()
    # accepts an optional ``state`` it will use/mutate. If run() owns its State internally
    # instead, this needs a different seam -- flagged to the implementer.
    state = State()
    fetch = recording_fetch(endpoint)
    records = await asyncio.wait_for(
        run(seed, fetch, out_dir=tmp_path, state=state), timeout=RUN_TIMEOUT
    )

    assert normalize(seed) in saved_norms(records)
    assert state.pause_until > 0.0  # the global back-pressure deadline was advanced


# ---------------------------------------------------------------------------
# 7 — Termination: the run completes and returns the expected records (section 7)
# ---------------------------------------------------------------------------


async def test_run_terminates_and_returns_records(tmp_path):
    # A small connected graph. Completion within RUN_TIMEOUT implicitly proves the
    # queue.join()/task_done() balance: a missing task_done would hang and trip the timeout.
    seed = f"{HOST}/index.html"
    a = f"{HOST}/a.html"
    b = f"{HOST}/b.html"

    endpoint = MockEndpoint()
    endpoint.add(seed, "text/html", html_page(a, b))
    endpoint.add(a, "text/html", html_page(b))  # a cross-link, to exercise dedup + join
    endpoint.add(b, "text/html", html_page())

    records, _calls = await crawl(endpoint, seed, tmp_path)

    saved = saved_norms(records)
    assert saved == {normalize(seed), normalize(a), normalize(b)}


# ---------------------------------------------------------------------------
# 8 — Synchronous dedup under concurrency: one target, many parents, fetched once (A3)
# ---------------------------------------------------------------------------


async def test_synchronous_dedup_under_concurrency(tmp_path):
    # Four parents processed concurrently by multiple workers all link the same target.
    # The check-and-add on the visited set must be synchronous, so the target is enqueued
    # (and fetched) exactly once no matter how the workers interleave.
    seed = f"{HOST}/index.html"
    parents = [f"{HOST}/p{i}.html" for i in range(4)]
    target = f"{HOST}/target.html"

    endpoint = MockEndpoint()
    endpoint.add(seed, "text/html", html_page(*parents))
    for p in parents:
        endpoint.add(p, "text/html", html_page(target))
    endpoint.add(target, "text/html", html_page())

    records, calls = await crawl(endpoint, seed, tmp_path, workers=5)

    assert calls.count(target) == 1
    assert len(records_for(records, target)) == 1


# ---------------------------------------------------------------------------
# 9 — process is invoked only for ok results, never for a failed fetch
# ---------------------------------------------------------------------------


async def test_process_called_only_for_ok_results(tmp_path, monkeypatch):
    # Spy on the processor the crawler calls, delegating to the real one. process must be
    # called for the good pages and NEVER for the 404 URL (a non-ok FetchResult saves
    # nothing and skips processing entirely).
    import crawler.processors as processors_mod

    real_process = processors_mod.process
    seen_results = []

    async def spy(result, *args, **kwargs):
        seen_results.append(result)
        return await real_process(result, *args, **kwargs)

    # The crawler imports ``process`` into its own namespace (from crawler.processors
    # import process); patching there intercepts the call it actually makes. If the spy is
    # never called (empty), the assertions below fail loudly rather than false-greening --
    # a signal that the patch target must be reconciled with the implementation.
    monkeypatch.setattr("crawler.crawler.process", spy)

    seed = f"{HOST}/index.html"
    good = f"{HOST}/good.html"
    missing = f"{HOST}/missing.html"  # 404

    endpoint = MockEndpoint()
    endpoint.add(seed, "text/html", html_page(good, missing))
    endpoint.add(good, "text/html", html_page())

    await crawl(endpoint, seed, tmp_path)

    processed_urls = {r.url for r in seen_results}
    assert good in processed_urls          # the spy really intercepted real work
    assert all(r.ok for r in seen_results)  # only ok results reach process
    assert missing not in processed_urls    # the 404 never reached process


# ---------------------------------------------------------------------------
# 10 — Links resolved against the page URL and domain-filtered via the one dedup key (A2)
# ---------------------------------------------------------------------------


async def test_relative_and_fragment_links_normalized_against_base(tmp_path):
    # The seed lives under a sub-path and links: a relative href (resolved against the page
    # URL), a fragment-only href (which normalizes back to the seed and must dedupe away),
    # and an off-host absolute href (filtered out). The fetched set must be exactly the
    # normalize(href, base=seed) values that pass same_domain.
    seed = f"{HOST}/dir/index.html"
    child_rel = "sub/child.html"
    child_abs = normalize(child_rel, base=seed)  # http://site.test/dir/sub/child.html
    off = f"{OTHER_HOST}/x.html"

    endpoint = MockEndpoint()
    endpoint.add(seed, "text/html", html_page(child_rel, "#section", off))
    endpoint.add(child_abs, "text/html", html_page())

    records, calls = await crawl(endpoint, seed, tmp_path)

    # Relative link resolved against the page URL and fetched.
    assert child_abs in calls
    assert normalize(child_abs) in saved_norms(records)
    # Fragment-only link normalizes to the seed: no second fetch of the seed.
    assert calls.count(seed) == 1
    # Off-host absolute link filtered out.
    assert off not in calls


# ---------------------------------------------------------------------------
# 11 — A non-HTML page enqueues nothing further (A2)
# ---------------------------------------------------------------------------


class FakeStore:
    """A tiny store test double that records calls instead of touching SQLite.

    Used to pin the store-call contract precisely (which method was called, with which
    record) without depending on crawler.store.Store's schema/threading at all.
    """

    def __init__(self):
        self.pending: list[tuple] = []
        self.saved: list = []
        self.failed: list = []

    async def upsert_pending(self, normalized_url, url, depth):
        self.pending.append((normalized_url, url, depth))

    async def mark_saved(self, record):
        self.saved.append(record)

    async def mark_failed(self, record):
        self.failed.append(record)


async def test_store_mark_failed_called_when_process_reports_failed_status(tmp_path, monkeypatch):
    """Regression for the Gemini-review finding: a successful FetchResult whose ``process``
    call nonetheless returns a ManifestRecord with status="failed" (process's own OSError
    -during-save path in processors.py) must be recorded via ``store.mark_failed``, not
    ``store.mark_saved``. The worker currently branches only on ``result.ok`` and always
    calls ``mark_saved`` inside that branch, so it would wrongly tell the store the page was
    saved (status='saved', http_status=200) when it never actually reached disk -- DB and
    manifest then disagree (violates A17).
    """
    seen_failed_record = None

    async def fake_process(result, out_dir, state, *, max_content_bytes):
        nonlocal seen_failed_record
        record = ManifestRecord(
            url=result.url,
            normalized_url=normalize(result.url),
            type="html",
            path="",  # never actually written to disk
            status="failed",  # process's own on-disk save failure
            content_type="text/html",
            size_bytes=0,
            metadata={"reason": "disk-write-error"},
            links=None,
        )
        seen_failed_record = record
        return record

    monkeypatch.setattr("crawler.crawler.process", fake_process)

    seed = f"{HOST}/index.html"
    endpoint = MockEndpoint()
    endpoint.add(seed, "text/html", html_page())

    fake_store = FakeStore()
    fetch = recording_fetch(endpoint)
    await asyncio.wait_for(
        run(seed, fetch, out_dir=tmp_path, store=fake_store), timeout=RUN_TIMEOUT
    )

    assert seen_failed_record is not None, "the fake process() must have been invoked"
    assert fake_store.saved == [], (
        "mark_saved must NOT be called for a record process() itself marked failed"
    )
    assert fake_store.failed == [seen_failed_record], (
        "mark_failed must be called with the process()-failed record"
    )


async def test_process_exception_yields_failed_record_not_a_silent_drop(tmp_path, monkeypatch):
    """A bug inside process() itself (anything other than its own OSError-on-save path,
    e.g. a classify()/metadata-extractor crash) must still surface as a status="failed"
    ManifestRecord, exactly like a fetch failure does. Before this fix, the worker's outer
    `except Exception` logged and moved on without appending anything, so the URL vanished
    from the manifest entirely -- breaking the "every fetched URL yields a row" invariant.
    """

    async def raising_process(result, out_dir, state, *, max_content_bytes):
        raise ValueError("boom: simulated processing bug")

    monkeypatch.setattr("crawler.crawler.process", raising_process)

    seed = f"{HOST}/index.html"
    endpoint = MockEndpoint()
    endpoint.add(seed, "text/html", html_page())

    fake_store = FakeStore()
    records, _ = await crawl(endpoint, seed, tmp_path, store=fake_store)

    failed = records_for(records, seed)
    assert len(failed) == 1, "the URL must still yield exactly one record, not silently vanish"
    assert failed[0].status == "failed"
    assert failed[0].metadata.get("reason") == "boom: simulated processing bug"
    assert fake_store.failed == failed
    assert fake_store.saved == []


async def test_worker_rechecks_pause_until_after_being_extended_mid_sleep(tmp_path, monkeypatch):
    """Regression for the Gemini-review finding: the worker's 429 back-pressure wait must
    re-check ``state.pause_until`` in a loop, because a second 429 (seen by another worker)
    can extend the shared deadline again while this worker is asleep. The current
    implementation checks the deadline once, sleeps once, then fetches unconditionally --
    silently ignoring any extension that happened mid-sleep.

    Seam: ``run(..., sleep=...)`` is the fully injectable seam crawler.py already exposes,
    forwarded into the worker's own back-pressure ``await sleep(...)``. We also patch
    ``crawler.crawler.time.monotonic`` to a deterministic fake clock (the worker's pause
    check reads real wall time otherwise), so the test needs no real waiting.

    The fake ``sleep`` simulates time passing by advancing the fake clock by the requested
    duration -- but on its FIRST invocation only, it ALSO extends ``state.pause_until``
    further, simulating a second 429 landing on another worker while this one slept. A
    correct (looping) implementation re-checks and sleeps again; the current implementation
    stops after one sleep and fetches immediately even though the clock has not yet reached
    the (newly extended) deadline.
    """
    import crawler.crawler as crawler_mod

    seed = f"{HOST}/index.html"
    endpoint = MockEndpoint()
    endpoint.add(seed, "text/html", html_page())

    clock = {"now": 1000.0}
    monkeypatch.setattr(crawler_mod.time, "monotonic", lambda: clock["now"])

    state = State()
    initial_deadline = clock["now"] + 1.0
    extended_deadline = clock["now"] + 5.0
    state.pause_until = initial_deadline

    sleep_calls: list[float] = []

    async def fake_sleep(seconds):
        sleep_calls.append(seconds)
        clock["now"] += seconds
        if len(sleep_calls) == 1:
            # A second 429 lands on another worker while we were "asleep": extend again.
            state.pause_until = extended_deadline

    fetch = recording_fetch(endpoint)

    await asyncio.wait_for(
        run(seed, fetch, out_dir=tmp_path, state=state, workers=1, sleep=fake_sleep),
        timeout=RUN_TIMEOUT,
    )

    assert len(sleep_calls) >= 2, (
        "the worker must re-check pause_until and sleep again after it was extended "
        f"mid-sleep; only slept {len(sleep_calls)} time(s)"
    )
    assert clock["now"] >= extended_deadline, (
        "the fetch must not happen until the clock has passed the truly-final pause_until"
    )
    assert fetch.calls == [seed]


async def test_non_html_asset_enqueues_nothing(tmp_path):
    # The seed links an image. The image is saved but has no ``links``, so it can spawn no
    # further fetches. The crawler must fetch exactly the seed and the image, nothing else.
    seed = f"{HOST}/index.html"
    image = f"{HOST}/logo.png"

    endpoint = MockEndpoint()
    endpoint.add(seed, "text/html", html_page(image))
    endpoint.add(image, "image/png", b"\x89PNG\r\n\x1a\nnot-a-real-png-but-routed-by-header")

    records, calls = await crawl(endpoint, seed, tmp_path)

    image_records = records_for(records, image)
    assert len(image_records) == 1
    assert image_records[0].type == "image"
    assert normalize(image) in saved_norms(records)
    # No fetch beyond the seed and the image asset.
    assert set(calls) == {seed, image}
