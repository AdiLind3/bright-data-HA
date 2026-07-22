# -*- coding: utf-8 -*-
"""Tests for crawler.fetcher — the retry / back-pressure state machine (PRD section 4).

Written test-first from PLAN_R2 section 3 (cases 1-11) before any implementation
exists. These are self-contained UNIT tests: they do NOT touch crawler.mock_api or
the network. Every branch is pinned by injecting three seams into fetch_with_retry:

  * a scripted fake ``fetch`` that returns a queued status sequence per call,
  * a shared fake clock + fake ``sleep`` so waits are recorded and instant, and
  * a deterministic ``rng`` so jitter is reproducible (0.0 = lower bound of a wait).

We assert on the RECORDED fake-sleep durations, never on wall-clock time, so the
suite runs instantly. We prefer asserting through the public ``fetch_with_retry``;
the two pure helpers ``_decide`` / ``_wait_seconds`` get light, loosely-coupled
direct tests because the plan requires that coverage.
"""

import base64

import pytest

from crawler.fetcher import fetch_with_retry, FetchResult, _decide, _wait_seconds
from crawler.state import State


# ---------------------------------------------------------------------------
# Test doubles — small, readable, and the whole reason every branch is pinnable.
# ---------------------------------------------------------------------------


def scripted_fetch(*responses):
    """An async ``fetch`` that yields each queued response envelope once, in order.

    Why: fetch_with_retry depends on a duck-typed ``async (url) -> envelope`` callable
    (Dependency Inversion). Scripting the exact status *sequence* an edge case needs —
    ``[500, 500, 200]``, ``[429, 200]`` — is how we drive every retry branch with zero
    network. Popping past the end raises IndexError, so an unexpected extra call surfaces
    as a real test failure (it means the fetcher retried more than the script allows).
    The list of URLs seen is exposed as ``.calls`` for call-count assertions.
    """
    seq = list(responses)
    calls = []

    async def _fetch(url):
        calls.append(url)
        return seq.pop(0)

    _fetch.calls = calls
    return _fetch


def always_raises(exc_type=ConnectionError):
    """An async ``fetch`` that raises on every call (a connection-error simulation).

    Why: a raised transport error must be treated as transient (retried, then a terminal
    ``reason="error"``) and must NEVER propagate out of fetch_with_retry. ``.calls`` counts
    how many attempts were made.
    """
    calls = []

    async def _fetch(url):
        calls.append(url)
        raise exc_type("simulated connection failure")

    _fetch.calls = calls
    return _fetch


def ok_envelope(body: bytes, content_type: str = "text/html") -> dict:
    """A 200 envelope whose ``body`` is base64-ASCII, exactly like the real endpoint.

    fetch_with_retry is expected to base64-DECODE this so FetchResult.body is raw bytes.
    """
    return {
        "statusCode": 200,
        "headers": {"Content-Type": content_type},
        "body": base64.b64encode(body).decode("ascii"),
    }


def status_envelope(status: int, headers: dict | None = None) -> dict:
    """A non-200 envelope: no body, optional headers (e.g. a Retry-After on a 429)."""
    return {"statusCode": status, "headers": headers or {}, "body": None}


class FakeClock:
    """A shared fake monotonic clock + async sleep injected as the ``now``/``sleep`` seams.

    Why: real ``asyncio.sleep`` would make the suite slow and non-deterministic, and we
    want to assert *how long the fetcher would have waited*. ``now()`` advances by exactly
    the duration passed to each awaited ``sleep(d)``, and every duration is recorded in
    ``.sleeps`` for assertions. Clock and sleep share one ``_t`` so a 429 pause computed
    from ``now()`` stays consistent with the time the fetcher spends sleeping.
    """

    def __init__(self, start: float = 0.0):
        self._t = start
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self._t

    async def sleep(self, duration: float) -> None:
        self.sleeps.append(duration)
        self._t += duration


# Deterministic jitter sources. The assumed jitter model (kept consistent across cases
# 5/7/8/10) is ADDITIVE and applied within the cap: a wait is base plus up to some
# implementation-chosen fraction of base scaled by rng() in [0, 1). Hence rng()==0.0 is
# the lower bound (exactly base) and rng()==1.0 the upper bound; the final wait never
# exceeds backoff_cap. Tests assert bounds, not an exact jitter fraction.
NO_JITTER = lambda: 0.0
MAX_JITTER = lambda: 1.0

SEED = "http://x.com/page"


# ---------------------------------------------------------------------------
# Case 1 — 200 success
# ---------------------------------------------------------------------------


async def test_200_returns_decoded_body_and_headers_one_call_no_sleep():
    # PLAN_R2 case 1: a 200 returns base64-decoded bytes + headers, ok=True, exactly
    # one call, and never sleeps.
    clock = FakeClock()
    payload = b"<html>hello</html>"
    fetch = scripted_fetch(ok_envelope(payload, content_type="text/html"))

    result = await fetch_with_retry(
        SEED, fetch, State(), sleep=clock.sleep, now=clock.now, rng=NO_JITTER
    )

    assert isinstance(result, FetchResult)
    assert result.ok is True
    assert result.status == 200
    assert result.reason == "ok"
    assert result.url == SEED
    assert result.body == payload  # decoded back to raw bytes
    assert result.headers.get("Content-Type") == "text/html"
    assert len(fetch.calls) == 1
    assert clock.sleeps == []


# ---------------------------------------------------------------------------
# Cases 2 & 3 — permanent failures (no retry, no sleep)
# ---------------------------------------------------------------------------


async def test_404_is_permanent_single_call_no_sleep():
    # PLAN_R2 case 2: 404 never retries.
    clock = FakeClock()
    fetch = scripted_fetch(status_envelope(404))

    result = await fetch_with_retry(
        SEED, fetch, State(), sleep=clock.sleep, now=clock.now, rng=NO_JITTER
    )

    assert result.ok is False
    assert result.status == 404
    assert result.reason == "permanent:404"
    assert result.body is None
    assert len(fetch.calls) == 1
    assert clock.sleeps == []


async def test_403_is_permanent_single_call_no_sleep():
    # PLAN_R2 case 3: 403 never retries.
    clock = FakeClock()
    fetch = scripted_fetch(status_envelope(403))

    result = await fetch_with_retry(
        SEED, fetch, State(), sleep=clock.sleep, now=clock.now, rng=NO_JITTER
    )

    assert result.ok is False
    assert result.status == 403
    assert result.reason == "permanent:403"
    assert result.body is None
    assert len(fetch.calls) == 1
    assert clock.sleeps == []


# ---------------------------------------------------------------------------
# Case 4 — 500 then 200: transient retry then success
# ---------------------------------------------------------------------------


async def test_500_then_200_retries_once_then_succeeds():
    # PLAN_R2 case 4: one transient 500, one backoff wait, then a 200.
    clock = FakeClock()
    payload = b"recovered"
    fetch = scripted_fetch(status_envelope(500), ok_envelope(payload))

    result = await fetch_with_retry(
        SEED, fetch, State(), sleep=clock.sleep, now=clock.now, rng=NO_JITTER
    )

    assert result.ok is True
    assert result.reason == "ok"
    assert result.body == payload
    assert len(fetch.calls) == 2
    # Exactly one backoff wait — we sleep BEFORE the retry, not after success.
    assert len(clock.sleeps) == 1
    assert clock.sleeps[0] <= 30.0


# ---------------------------------------------------------------------------
# Case 5 — 500 x max_attempts: exhaustion
# ---------------------------------------------------------------------------


async def test_500_exhausts_after_max_attempts():
    # PLAN_R2 case 5: max_attempts calls, terminal reason="exhausted:500". Pre-jitter
    # (rng=0.0) the backoff waits are non-decreasing and each is capped at backoff_cap.
    # We assume sleep-BEFORE-retry, so there are max_attempts-1 waits (no wait after the
    # final failed attempt when we give up). This count is an interface assumption for
    # the implementer.
    clock = FakeClock()
    max_attempts = 4
    backoff_cap = 30.0
    fetch = scripted_fetch(*[status_envelope(500) for _ in range(max_attempts)])

    result = await fetch_with_retry(
        SEED,
        fetch,
        State(),
        max_attempts=max_attempts,
        backoff_cap=backoff_cap,
        sleep=clock.sleep,
        now=clock.now,
        rng=NO_JITTER,
    )

    assert result.ok is False
    assert result.status == 500
    assert result.reason == "exhausted:500"
    assert len(fetch.calls) == max_attempts
    assert len(clock.sleeps) == max_attempts - 1
    # Non-decreasing (pre-jitter) and every wait respects the cap.
    assert clock.sleeps == sorted(clock.sleeps)
    assert all(wait <= backoff_cap for wait in clock.sleeps)


# ---------------------------------------------------------------------------
# Case 6 — 429 global back-pressure: pause advanced, url retried, budget untouched
# ---------------------------------------------------------------------------


async def test_429_advances_shared_pause_and_retries_url():
    # PLAN_R2 case 6a: a 429 with Retry-After advances the SHARED state.pause_until to
    # about now + Retry-After and retries the SAME url to success.
    clock = FakeClock()  # starts at t=0
    state = State()
    fetch = scripted_fetch(
        status_envelope(429, headers={"Retry-After": "5"}),
        ok_envelope(b"after pause"),
    )

    result = await fetch_with_retry(
        SEED, fetch, state, sleep=clock.sleep, now=clock.now, rng=NO_JITTER
    )

    assert result.ok is True
    assert len(fetch.calls) == 2  # retried the same url
    # Shared pause advanced to ~ now(=0) + 5s so OTHER workers also throttle.
    assert state.pause_until == pytest.approx(5.0, abs=0.5)


async def test_429_does_not_consume_the_500_attempt_budget():
    # PLAN_R2 case 6b: a leading 429 is "free" — it must not count against the 500
    # attempt budget. With max_attempts=4, script [429, 500, 500, 500, 500]: the four
    # 500s still get their full budget, so total calls = 1 (429) + 4 (500) = 5 and the
    # result is exhausted:500.
    clock = FakeClock()
    max_attempts = 4
    fetch = scripted_fetch(
        status_envelope(429),
        status_envelope(500),
        status_envelope(500),
        status_envelope(500),
        status_envelope(500),
    )

    result = await fetch_with_retry(
        SEED,
        fetch,
        State(),
        max_attempts=max_attempts,
        sleep=clock.sleep,
        now=clock.now,
        rng=NO_JITTER,
    )

    assert result.ok is False
    assert result.reason == "exhausted:500"
    assert len(fetch.calls) == 1 + max_attempts  # the 429 was free


async def test_429_exhausts_after_max_backpressure_attempts():
    # Capped 429 retries: persistent 429 responses exit after max_backpressure_attempts.
    clock = FakeClock()
    max_backpressure = 3
    fetch = scripted_fetch(*[status_envelope(429) for _ in range(max_backpressure)])

    result = await fetch_with_retry(
        SEED,
        fetch,
        State(),
        max_backpressure_attempts=max_backpressure,
        sleep=clock.sleep,
        now=clock.now,
        rng=NO_JITTER,
    )

    assert result.ok is False
    assert result.status == 429
    assert result.reason == "exhausted:429"
    assert len(fetch.calls) == max_backpressure
    assert len(clock.sleeps) == max_backpressure - 1


async def test_429_exhausts_with_default_max_backpressure_attempts():
    # Persistent 429s with default max_backpressure_attempts=5 exit with exhausted:429 after 5 calls.
    clock = FakeClock()
    fetch = scripted_fetch(*[status_envelope(429) for _ in range(5)])

    result = await fetch_with_retry(
        SEED,
        fetch,
        State(),
        sleep=clock.sleep,
        now=clock.now,
        rng=NO_JITTER,
    )

    assert result.ok is False
    assert result.status == 429
    assert result.reason == "exhausted:429"
    assert len(fetch.calls) == 5
    assert len(clock.sleeps) == 4


async def test_transient_429_multiple_then_200_succeeds():
    # Transient 429s (2x 429 followed by 200) succeed after sleeping.
    clock = FakeClock()
    payload = b"success_after_2_429s"
    fetch = scripted_fetch(
        status_envelope(429),
        status_envelope(429),
        ok_envelope(payload),
    )

    result = await fetch_with_retry(
        SEED,
        fetch,
        State(),
        sleep=clock.sleep,
        now=clock.now,
        rng=NO_JITTER,
    )

    assert result.ok is True
    assert result.status == 200
    assert result.reason == "ok"
    assert result.body == payload
    assert len(fetch.calls) == 3
    assert len(clock.sleeps) == 2


# ---------------------------------------------------------------------------
# Cases 7, 8, 9 — Retry-After honoring, fallback, and the cap
# ---------------------------------------------------------------------------



async def test_429_honors_retry_after_header_over_computed_backoff():
    # PLAN_R2 case 7: Retry-After "5" makes the wait ~5s, distinct from the (smaller)
    # computed backoff for an early attempt. rng=0.0 removes jitter for a clean assert.
    clock = FakeClock()
    fetch = scripted_fetch(
        status_envelope(429, headers={"Retry-After": "5"}),
        ok_envelope(b"ok"),
    )

    result = await fetch_with_retry(
        SEED, fetch, State(), sleep=clock.sleep, now=clock.now, rng=NO_JITTER
    )

    assert result.ok is True
    assert len(clock.sleeps) == 1
    assert clock.sleeps[0] == pytest.approx(5.0)


async def test_429_without_retry_after_falls_back_to_capped_backoff():
    # PLAN_R2 case 8: no Retry-After -> a computed backoff wait within [0, cap].
    clock = FakeClock()
    backoff_cap = 30.0
    fetch = scripted_fetch(status_envelope(429), ok_envelope(b"ok"))

    result = await fetch_with_retry(
        SEED,
        fetch,
        State(),
        backoff_cap=backoff_cap,
        sleep=clock.sleep,
        now=clock.now,
        rng=NO_JITTER,
    )

    assert result.ok is True
    assert len(clock.sleeps) == 1
    assert 0 <= clock.sleeps[0] <= backoff_cap


async def test_backoff_never_exceeds_cap_even_for_huge_retry_after():
    # PLAN_R2 case 9: a hostile Retry-After ("9999") must be clamped to backoff_cap.
    clock = FakeClock()
    backoff_cap = 8.0
    fetch = scripted_fetch(
        status_envelope(429, headers={"Retry-After": "9999"}),
        ok_envelope(b"ok"),
    )

    result = await fetch_with_retry(
        SEED,
        fetch,
        State(),
        backoff_cap=backoff_cap,
        sleep=clock.sleep,
        now=clock.now,
        rng=NO_JITTER,
    )

    assert result.ok is True
    assert len(clock.sleeps) == 1
    assert clock.sleeps[0] <= backoff_cap


# ---------------------------------------------------------------------------
# Case 10 — jitter present but bounded (asserted through the public path)
# ---------------------------------------------------------------------------


async def test_jitter_is_bounded_between_min_and_max_rng():
    # PLAN_R2 case 10: for the same 500 backoff, rng=0.0 is the lower bound and rng=1.0
    # the upper bound; both stay within the cap. We assert BOUNDS (low <= high <= cap),
    # not an exact jitter fraction, so the implementer picks the fraction freely.
    backoff_cap = 30.0

    low_clock = FakeClock()
    await fetch_with_retry(
        SEED,
        scripted_fetch(status_envelope(500), ok_envelope(b"ok")),
        State(),
        backoff_cap=backoff_cap,
        sleep=low_clock.sleep,
        now=low_clock.now,
        rng=NO_JITTER,
    )

    high_clock = FakeClock()
    await fetch_with_retry(
        SEED,
        scripted_fetch(status_envelope(500), ok_envelope(b"ok")),
        State(),
        backoff_cap=backoff_cap,
        sleep=high_clock.sleep,
        now=high_clock.now,
        rng=MAX_JITTER,
    )

    low_wait = low_clock.sleeps[0]
    high_wait = high_clock.sleeps[0]
    assert 0 <= low_wait <= high_wait <= backoff_cap


# ---------------------------------------------------------------------------
# Case 11 — fetch raises: transient, then terminal, never propagates
# ---------------------------------------------------------------------------


async def test_fetch_exception_is_retried_then_returns_error_reason():
    # PLAN_R2 case 11: a fetch that raises every time is retried up to max_attempts,
    # then returns ok=False, reason="error". The exception must never escape.
    clock = FakeClock()
    max_attempts = 4
    fetch = always_raises(ConnectionError)

    result = await fetch_with_retry(
        SEED,
        fetch,
        State(),
        max_attempts=max_attempts,
        sleep=clock.sleep,
        now=clock.now,
        rng=NO_JITTER,
    )

    assert result.ok is False
    assert result.reason == "error"
    assert result.body is None
    assert len(fetch.calls) == max_attempts


# ---------------------------------------------------------------------------
# Pure-function coverage — _decide (loosely coupled to the internal representation)
# ---------------------------------------------------------------------------


def test_decide_returns_a_stable_non_none_decision_per_status():
    # Every in-scope status maps to SOME decision; none is None.
    for status in (200, 404, 403, 429, 500):
        assert _decide(status) is not None


def test_decide_separates_the_four_distinct_actions():
    # PLAN_R2 section 2 defines Decision as {RETURN | PERMANENT | BACKPRESSURE | RETRY}.
    # We assert observable *grouping* without hard-coding the enum values:
    #   - 200 (return), 429 (back-pressure) and 500 (retry) are three distinct actions,
    #   - 404 and 403 share the SAME action (both permanent).
    # This assumes _decide yields the action alone (not action+status); flagged to the
    # implementer. Behavioral coverage above does not depend on this assumption.
    assert len({_decide(200), _decide(429), _decide(500)}) == 3
    assert _decide(404) == _decide(403)
    assert _decide(200) != _decide(404)


# ---------------------------------------------------------------------------
# Pure-function coverage — _wait_seconds (Retry-After, fallback, cap, growth)
# ---------------------------------------------------------------------------


def test_wait_seconds_honors_retry_after_seconds():
    # Seconds form of Retry-After is used verbatim (within the cap), pre-jitter.
    wait = _wait_seconds({"Retry-After": "5"}, 1, 30.0, NO_JITTER)
    assert wait == pytest.approx(5.0)


def test_wait_seconds_http_date_falls_back_to_computed_backoff():
    # An HTTP-date Retry-After is NOT parsed; it falls back to the same value we would
    # compute with no header at all (decoupled from the exact backoff formula).
    date_headers = {"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"}
    with_date = _wait_seconds(date_headers, 1, 30.0, NO_JITTER)
    without_header = _wait_seconds({}, 1, 30.0, NO_JITTER)
    assert with_date == pytest.approx(without_header)


def test_wait_seconds_never_exceeds_cap():
    # A very high attempt count must still clamp to the cap.
    assert _wait_seconds({}, 100, 8.0, NO_JITTER) <= 8.0


def test_wait_seconds_grows_with_attempt_pre_jitter():
    # Pre-jitter (rng=0.0), the computed backoff is non-decreasing in attempt and grows
    # overall (early attempts are below the cap for cap=30.0).
    w1 = _wait_seconds({}, 1, 30.0, NO_JITTER)
    w2 = _wait_seconds({}, 2, 30.0, NO_JITTER)
    w3 = _wait_seconds({}, 3, 30.0, NO_JITTER)
    assert w1 <= w2 <= w3
    assert w1 < w3
