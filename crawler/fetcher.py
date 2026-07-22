# -*- coding: utf-8 -*-
"""Fetcher — the single retry / back-pressure state machine (PRD section 4).

``fetch_with_retry`` wraps the injected black-box endpoint with the project's one
retry policy and returns a ``FetchResult``. HTTP outcomes come back as values, never
exceptions, so a bad URL can never crash a worker. 429 is global and free; 500 is
local and budgeted. The only sleep is the injected ``sleep`` seam.
"""

from __future__ import annotations

import asyncio
import base64
import enum
import logging
import random
import time
from dataclasses import dataclass

from crawler.state import State

logger = logging.getLogger(__name__)

# Jitter (0..20% above base) decorrelates workers that failed in lockstep so they do
# not retry in phase. rng()==0.0 yields exactly the base wait.
_JITTER_FRACTION = 0.2

_RETRY_AFTER = "retry-after"

# 429 is global and free, so its fallback backoff must not depend on the local 500 budget.
_BACKPRESSURE_ATTEMPT = 1


@dataclass(frozen=True)
class FetchResult:
    """The definitive outcome of fetching one URL."""

    url: str
    status: int
    ok: bool
    headers: dict[str, str]
    body: bytes | None
    reason: str  # "ok" | "permanent:404" | "permanent:403" | "exhausted:500" | "error"


class Decision(enum.Enum):
    RETURN = enum.auto()  # 200
    PERMANENT = enum.auto()  # 404 / 403
    BACKPRESSURE = enum.auto()  # 429
    RETRY = enum.auto()  # 500 and any other unexpected status


def _decide(status: int) -> Decision:
    """Map an HTTP status to its action. The only place status branching lives.

    Unknown statuses are treated as transient RETRY (bounded by the budget) rather than
    permanent, so a surprise code never drops a page the endpoint might serve on retry.
    """
    if status == 200:
        return Decision.RETURN
    if status in (403, 404):
        return Decision.PERMANENT
    if status == 429:
        return Decision.BACKPRESSURE
    return Decision.RETRY


def _retry_after_seconds(headers: dict[str, str]) -> float | None:
    """Retry-After as seconds, or None if absent/non-numeric (HTTP-date is not parsed)."""
    for name, value in headers.items():
        if name.lower() == _RETRY_AFTER:
            try:
                return float(value)
            except (TypeError, ValueError):
                return None
    return None


def _wait_seconds(
    headers: dict[str, str], attempt: int, cap: float, rng=random.random
) -> float:
    """Seconds to wait before the next attempt: Retry-After first, else capped backoff.

    The base is clamped to [0, cap] before jitter so a hostile or negative Retry-After
    can neither exceed the cap nor produce a negative sleep, and rng()==0.0 returns base.
    """
    retry_after = _retry_after_seconds(headers)
    base = retry_after if retry_after is not None else float(2 ** attempt)
    base = min(max(base, 0.0), cap)
    return min(base + rng() * _JITTER_FRACTION * base, cap)


async def fetch_with_retry(
    url: str,
    fetch,
    state: State,
    *,
    max_attempts: int = 4,
    max_backpressure_attempts: int = 5,
    backoff_cap: float = 30.0,
    sleep=asyncio.sleep,
    now=time.monotonic,
    rng=random.random,
) -> FetchResult:
    """Fetch ``url`` through the duck-typed ``fetch``, applying the one retry policy.

    ``sleep`` / ``now`` / ``rng`` are injectable seams (real defaults) so production
    callers pass none and tests pin every branch. ``attempt`` is the per-request budget
    for 500s and transport errors; a 429 consumes none of it. 429 retries are capped by
    ``max_backpressure_attempts``. We sleep before a retry, never after giving up.
    """
    attempt = 0
    backpressure_attempts = 0
    last_status = 0

    while True:
        try:
            envelope = await fetch(url)
        except (ConnectionError, TimeoutError, OSError) as exc:
            # Narrow on purpose: only transport failures are transient, so a real bug
            # (e.g. a KeyError parsing the envelope) still surfaces instead of hiding here.
            attempt += 1
            if attempt >= max_attempts:
                logger.info("fetch %s exhausted after %d transport errors", url, attempt)
                return FetchResult(url, last_status, False, {}, None, "error")
            wait = _wait_seconds({}, attempt, backoff_cap, rng)
            logger.debug("fetch %s transport error (%s); retry %d in %.2fs", url, exc, attempt, wait)
            await sleep(wait)
            continue

        last_status = envelope["statusCode"]
        decision = _decide(last_status)

        if decision is Decision.RETURN:
            raw = envelope["body"]  # guard a null body so an empty 200 never crashes decode
            body = base64.b64decode(raw) if raw else b""
            return FetchResult(url, last_status, True, envelope["headers"], body, "ok")

        if decision is Decision.PERMANENT:
            logger.debug("fetch %s permanent %d", url, last_status)
            return FetchResult(url, last_status, False, {}, None, f"permanent:{last_status}")

        if decision is Decision.BACKPRESSURE:
            backpressure_attempts += 1
            if backpressure_attempts >= max_backpressure_attempts:
                logger.info("fetch %s exhausted after %d backpressure (429) attempts", url, backpressure_attempts)
                return FetchResult(url, last_status, False, {}, None, f"exhausted:{last_status}")
            wait = _wait_seconds(envelope["headers"], _BACKPRESSURE_ATTEMPT, backoff_cap, rng)
            state.advance_pause(now() + wait)
            logger.info("fetch %s got 429; global pause advanced to %.2f", url, state.pause_until)
            await sleep(max(0.0, state.pause_until - now()))
            continue

        # Decision.RETRY — a transient 500, consuming the per-request budget.
        attempt += 1
        if attempt >= max_attempts:
            logger.info("fetch %s exhausted after %d attempts (status %d)", url, attempt, last_status)
            return FetchResult(url, last_status, False, {}, None, f"exhausted:{last_status}")
        wait = _wait_seconds(envelope["headers"], attempt, backoff_cap, rng)
        logger.debug("fetch %s status %d; retry %d in %.2fs", url, last_status, attempt, wait)
        await sleep(wait)
