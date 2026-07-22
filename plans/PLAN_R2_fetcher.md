# PLAN R2 — Fetcher / retry state machine (`fetcher.py`)

_Phase 2 deep-dive for roadmap item **R2**. Test-first. This is the graded heart of the
assignment — the retry/back-pressure logic they explicitly said they are testing._

**Dependency clarification (re: R0):** R2's *unit tests* depend on **nothing from R0** — they
inject a tiny scripted fake callable (§3). R0's `mock_api` is only exercised later in local /
integration runs (R4) and the eval harness. R2 also uses R1's `normalize` for log keys and the
shared `pause_until` on `state.py`. The endpoint is a **duck-typed callable, not a formal
interface** — see §2.

---

## 1. Scope

**Builds:** `crawler/fetcher.py` — one public coroutine that wraps the black-box endpoint with
the single retry/back-pressure policy (PRD §4):

- `fetch_with_retry(url, ...) -> FetchResult` — call the endpoint, apply the status→decision map,
  honor global 429 back-pressure, return either success (body + headers) or a terminal failure.

**Does NOT build (YAGNI line):**
- No content classification, no saving, no link extraction (that is R3). The fetcher returns raw
  bytes + headers; it does not care what they are.
- No token bucket, no circuit breaker, no per-host rate config (PRD §2 out-of-scope; at ~5
  workers, backoff+jitter is enough per BEST_PRACTICES).
- No redirect / 3xx handling (PRD §2 — the status set has no 3xx; `Location` ignored by design).
- No queue/worker orchestration (that is R4). The fetcher is called *by* a worker; it does not
  own concurrency. It only **reads/writes the shared `pause_until`**, it does not manage workers.
- Does not decide dedup or domain scope (that is R1/R4). One URL in, one result out.

---

## 2. Interfaces (public signatures + the one job of each)

```python
@dataclass(frozen=True)
class FetchResult:
    url: str                       # the requested URL (as given)
    status: int                    # last statusCode seen
    ok: bool                       # True only on 200
    headers: dict[str, str]        # response headers (Content-Type, etc.), empty on failure
    body: bytes | None             # content on 200, else None
    reason: str                    # "ok" | "permanent:404" | "permanent:403" | "exhausted:500" | "error"

async def fetch_with_retry(
    url: str,
    fetch,                         # duck-typed: any async callable url -> {statusCode, headers, body}
    state: State,                  # holds shared pause_until (global 429 back-pressure)
    *,
    max_attempts: int = 4,         # cap for 500 retries
    backoff_cap: float = 30.0,     # seconds; upper bound on any single wait
) -> FetchResult:
    """One job: fetch `url` through `fetch`, applying the single status->decision policy,
    and return a definitive FetchResult. Never raises for HTTP outcomes — failures are values.
    """
```

**The endpoint contract is a duck-typed callable, not a class.** `fetch` is *any* async callable
`async (url: str) -> RawResponse`, where `RawResponse` is the raw `{statusCode, headers, body}`
mapping straight from the spec's JSON (a plain `dict`/`Mapping`, accessed by key — dynamic, not a
wrapped type). No ABC, no inheritance, nothing to implement. Three things satisfy it structurally
and interchangeably: the real client, R0's `mock_api`, and the in-test scripted fake (§3).
- *Optional, non-binding:* a `typing.Protocol` may be declared purely for editor/type-checker
  hints. It is structural — nothing has to subclass it, and it is never a runtime dependency. If
  it adds ceremony without value in review, drop it; the duck-typed callable stands on its own.

Supporting (private) pieces, each one job:
- `_decide(status) -> Decision` — the pure status→action map (`RETURN | PERMANENT | BACKPRESSURE
  | RETRY`). Pure and unit-testable in isolation.
- `_wait_seconds(headers, attempt, cap) -> float` — Retry-After-first, else capped exponential
  backoff **with jitter**. Pure given its inputs (jitter injected/seedable for tests — see §5).

---

## 3. Test plan (TDD — tests first, owned by the **test-author** subagent)

`tests/test_fetcher.py`, written **before** `fetcher.py`, driven by a **scripted fake fetch** that
returns a queued sequence of responses per call (no real IO, no real sleep). The test-author
subagent also injects a fake `asyncio.sleep`/clock so tests are instant and assert *how long* we
would have waited.

**How edge cases get verified without a rigid interface** — the fake is a ~10-line test double,
distinct from R0's `mock_api`, and it is the whole reason we can pin every branch deterministically:

```python
def scripted_fetch(*responses):          # e.g. scripted_fetch({"statusCode":500}, {"statusCode":500}, {"statusCode":200,...})
    seq = list(responses)
    async def _fetch(url):
        return seq.pop(0)                # next scripted response; asserts we called exactly N times
    return _fetch
```

Because `fetch` is just a callable, the test injects one that scripts the exact status *sequence*
an edge case needs — `[500, 500, 200]` for retry-then-succeed, `[500]*4` for exhaustion, a
`429{Retry-After:5}` then `200` for back-pressure, or a raising callable for a connection error.
The same-URL-different-code behavior the spec calls out is simply a sequence with different codes.
This keeps R2 fully testable with **zero** dependency on R0 — R0's `mock_api` (stateful, serves
real fixture bytes) is for local/integration runs, not for these unit assertions.

Cases (map to PRD §4 + A6/A7):
1. **200 → returned:** `ok=True`, body + headers passed through, one call made.
2. **404 → no retry:** single call, `ok=False`, `reason="permanent:404"`, no sleep.
3. **403 → no retry:** single call, `reason="permanent:403"`, no sleep.
4. **500 then 200 → retried then success:** two calls, `ok=True`, exactly one backoff wait.
5. **500 x N → exhausted:** `max_attempts` calls, `ok=False`, `reason="exhausted:500"`; waits are
   capped at `backoff_cap` and increase (monotonic pre-cap).
6. **429 → global pause set + retried:** on 429, `state.pause_until` is advanced; the URL is
   retried after the pause; a 429 does **not** consume the 500 attempt budget.
7. **429 honors `Retry-After`:** header `Retry-After: 5` → pause is ~5s (not the computed backoff).
8. **429 without `Retry-After`:** falls back to capped exponential backoff.
9. **Backoff is capped:** a large attempt/Retry-After never waits beyond `backoff_cap`.
10. **Jitter present but bounded:** wait ∈ [base, base*(1+jitter)] (seedable RNG → deterministic).
11. **Fetch raises (connection error) → treated transient:** retried up to `max_attempts`, then
    `reason="error"` (never propagates the exception to the caller).

`_decide` and `_wait_seconds` also get direct pure-function unit tests (fast, exhaustive over the
5 status codes and a range of attempts).

---

## 4. Key decisions & tradeoffs (only what matters here)

- **Dependency Inversion via an injected duck-typed `fetch`** (CLAUDE.md, FINDINGS §3):
  `fetch_with_retry` takes the endpoint call as a plain callable parameter — **no interface class,
  no ABC**. Any `async (url) -> {statusCode, headers, body}` satisfies it, so the real client, the
  R0 mock, and the scripted test fake are swappable with zero ceremony and tests need no network.
  This is the single most important structural choice in this module. "Dynamic" is the point:
  depend on the *shape* of the call, not on a declared type.
- **Failures are return values, not exceptions** (PRD §4, A10): HTTP outcomes (404/exhausted/error)
  come back as a `FetchResult`, so a bad URL can never crash a worker — the worker just logs the
  result and moves on. Only truly unexpected bugs would raise.
- **429 is global; 500 is local** (FINDINGS §2 "why global back-pressure"): 429 advances the
  shared `pause_until` in `state` (slows *all* workers = "don't overwhelm the API"); 500 uses a
  per-request attempt counter. 429 does not count against the 500 budget (BEST_PRACTICES:
  "429 deserves more retries than 5xx").
- **Retry-After-first, capped backoff, with jitter** (BEST_PRACTICES idioms 1 & 2): honor the
  header when present; else exponential backoff capped at 30–60s; add jitter to avoid a
  synchronized retry storm — one line, and *naming why* is what a "we read every line" reviewer
  rewards.
- **Single `_decide` map** = the one retry policy (CLAUDE.md §6): no status logic lives anywhere
  else in the codebase.

Settled upstream — do not re-litigate: which statuses retry (the table is fixed), async-not-threads,
no token bucket.

---

## 5. Risks / traps

- **Blocking sleep** — using `time.sleep` instead of `asyncio.sleep` freezes the event loop and
  collapses concurrency to 1 (FINDINGS §4 / BEST_PRACTICES). Must be `await asyncio.sleep(...)`.
  Tests inject a fake async sleep to both assert durations and stay instant.
- **429 pause race** — many workers hitting 429 near-simultaneously must not each stack the pause
  into the far future. Mitigation: set `pause_until = max(now + wait, pause_until)` (advance, don't
  add); workers *read* `pause_until` and wait until it before their next call. Keep the read/set
  simple and synchronous — no long await while holding a notion of "the" pause.
- **Unbounded backoff** — forgetting the cap lets a hostile `Retry-After` or high attempt count
  stall the crawler for minutes. Test #9 guards the cap.
- **Retry-After parsing** — the header may be seconds (`"5"`) or an HTTP-date. Scope decision:
  support the **seconds** form (what the mock emits); if a date appears, fall back to computed
  backoff rather than mis-parsing. State this in a comment so it reads as a decision.
- **Swallowing real bugs** — catching `Exception` around the fetch to make failures values could
  hide programming errors. Mitigation: catch narrowly (connection/timeout-style errors) as
  transient; let unexpected exceptions surface in dev. Code review checks the except is not bare.
- **`pause_until` ownership** — the fetcher reads/writes it but does not *create* worker waits; the
  worker loop (R4) is responsible for honoring `pause_until` before dequeue-fetch. Keep the
  contract explicit so the two modules agree (documented in both plans).

---

## 6. Definition of done

- [ ] `tests/test_fetcher.py` written first by the test-author subagent (fake fetch + fake sleep),
      failing against a stub `fetcher.py`.
- [ ] `crawler/fetcher.py` greens all §3 cases; `_decide` and `_wait_seconds` covered directly.
- [ ] No blocking IO: only `await asyncio.sleep`; the endpoint call is injected, never hard-wired.
- [ ] Failures are returned as `FetchResult`, never raised for HTTP outcomes; except clause is
      narrow (not bare).
- [ ] Backoff honors Retry-After, is capped, and has jitter with a stated reason (comment).
- [ ] 429 advances shared `pause_until`; 500 uses the per-request attempt budget; the two are
      independent.
- [ ] Gemini review (`consult_gemini_with_files` on `fetcher.py` + `state.py` + `test_fetcher.py`)
      run; focus: the status map correctness, no blocking sleep, 429-global vs 500-local, cap +
      jitter, narrow except. Findings surfaced and addressed.
- [ ] `PROGRESS.md` updated; permission requested before commit.

---

## 7. Delegation (build session)

Per `CLAUDE.md`, ReAct throughout:
1. **test-author subagent** — writes `tests/test_fetcher.py` from PRD §4 + this plan's §3, using a
   scripted fake fetch and injected clock. Does not write `fetcher.py`.
2. **implementer subagent** — writes `crawler/fetcher.py` (and the minimal `state.py` surface it
   needs: `pause_until` accessor) to green the tests without editing them.
3. **Gemini review** — `consult_gemini_with_files` with the §6 focus list; address findings.
4. Surface findings → **ask permission** → commit (one concern: "R2: fetch_with_retry state machine
   + retry/back-pressure, test-first") → update `PROGRESS.md`.

> Cross-section note: `state.py` is *introduced* here (just the `pause_until` piece) and *extended*
> in R4 (visited set, filename registry). Keep R2's `state.py` change minimal; R4's plan owns the
> rest so the two don't collide.
