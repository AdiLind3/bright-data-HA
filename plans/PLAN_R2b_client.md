# PLAN R2b — Live endpoint adapter (`client.py`)

_Phase 2 deep-dive for the **live-endpoint adapter**, a companion to R2. Small module. Its whole
job is to make the crawler run "as if the endpoint is live" (assignment §The Fetch API) by turning
the real HTTP service into the duck-typed `fetch` callable R2 already expects. Test-first for the
envelope parsing + body decoding._

---

## 1. Scope

**Builds:** `crawler/client.py` — one async callable that satisfies R2's duck-typed `fetch`
contract (`async (url) -> {statusCode, headers, body}`), talking to the real service:

- `async def fetch_url(url: str, *, session=None, base="http://mock-api.mock.com/fetch") -> dict`
  — `GET {base}?url=<percent-encoded url>`, parse the JSON envelope, **base64-decode `body`** to
  `bytes` (`null` preserved), and return the raw `{statusCode, headers, body}` mapping.

**Does NOT build (YAGNI line):**
- No retry/backoff/back-pressure (that is R2's `fetch_with_retry`, which *wraps* this callable).
- No classification, saving, or link extraction (R3).
- No auth, no proxy, no connection-pool tuning beyond a reused `aiohttp`/`httpx` session.
- No response caching.

**Relationship to `mock_api.py` (R0):** both produce the **same wire shape** — same
`{statusCode, headers, body}` mapping with the **same base64 body convention** — so the real client
and the mock are swap-in identical everywhere `fetch` is injected. `client.py` is the concrete
`fetch` for real runs; `mock_api` is it for local/eval runs.

---

## 2. Interface

```python
async def fetch_url(
    url: str,
    *,
    session=None,                                   # reused aiohttp/httpx session (DI; optional)
    base: str = "http://mock-api.mock.com/fetch",
) -> dict:                                          # {"statusCode": int, "headers": dict, "body": bytes|None}
    """One job: fetch `url` through the live endpoint and return the raw response mapping.
    GET base?url=<percent-encoded url>; parse JSON; base64-decode `body` to bytes (null preserved).
    Non-blocking (aiohttp/httpx). Raises only on transport errors — R2's fetch_with_retry catches
    those and treats them as transient (reason='error')."""
```

- **Signature is a plain async callable** — no class, no ABC (mirrors R2's duck-typed decision).
  A partial/closure binding `session` + `base` produces the exact `async (url) -> dict` R2 wants.
- Transport errors (connection/timeout) **propagate**: R2 already treats a raising `fetch` as
  transient and retries, so the adapter stays dumb and honest (no swallowing here).

---

## 3. Wire-format assumption (the documented decision)

The spec types `body` as `Buffer | null`, but the response is JSON and JSON has no byte type.
**Assumption:** binary payloads (images, PDFs, video) arrive **base64-encoded** as a JSON string;
the adapter base64-decodes them into `bytes`. A `null` body stays `None`. Text bodies are handled
the same way (base64) for one uniform path — decided in review whether text may also arrive as a
plain string; if so, decode-if-base64-else-encode-utf8, kept in **one** helper.

- This is the **only** place the assumption lives. If the live endpoint differs (raw base64 vs.
  data-URI vs. hex), only `client.py` (and the mirroring `mock_api`) change — nothing downstream.
- Stated explicitly in the **README assumptions** section and PRD §10.

---

## 4. Test plan (TDD — tests first, owned by the **test-author** subagent)

`tests/test_client.py`, written **before** `client.py`, using an **injected fake session/transport**
(no network) that returns a canned JSON envelope:

1. **Happy path:** JSON `{statusCode:200, headers:{...}, body:<base64>}` → returns `statusCode=200`,
   headers passed through verbatim, `body` is the **decoded bytes**.
2. **Null body:** `body: null` → `body is None` (e.g. a 404/403 envelope), no decode attempt.
3. **URL encoding:** a `url` with `?`, `&`, spaces, non-ASCII → percent-encoded exactly once into
   the `url` query param of the request (assert the requested URL).
4. **Headers preserved:** `Content-Type`, `Retry-After`, etc. reach the caller unchanged (R2 and R3
   depend on them).
5. **Non-200 envelope:** `{statusCode:429, headers:{Retry-After:5}, body:null}` → returned as-is
   (the adapter does not act on status; R2 does).
6. **Transport error:** the fake session raises → `fetch_url` propagates (R2's contract catches it).
7. **Base64 round-trip:** a known bytes fixture → base64 in the envelope → decoded bytes equal the
   fixture (guards the core assumption).

---

## 5. Key decisions & tradeoffs

- **Adapter, not embedded in `fetcher.py`** (SRP): R2 owns *policy* (retry/back-pressure); `client`
  owns *transport* (HTTP + envelope decode). Keeping them apart means R2's tests need no HTTP and
  the adapter's tests need no retry logic — each stays sharp. (User chose "add `client.py`".)
- **Duck-typed callable, session injected** (DI, mirrors R2/R3): the reused session is passed in so
  the app opens one session and closes it cleanly (`cli.py` owns its lifecycle).
- **Base64 body, decoded in one helper** (the documented assumption): a single decode site, easy to
  change if the real encoding differs.
- **Transport errors propagate** (do not swallow here): R2 is the one place that turns failures into
  values; duplicating that in the adapter would blur the seam.

Settled upstream — do not re-litigate: the status→decision policy (R2), no retry in the adapter.

---

## 6. Risks / traps

- **Double-encoding the URL** — passing an already-encoded URL to the query builder can
  double-escape it. Use the client library's params mechanism once; test #3 pins it.
- **Blocking the loop** — must use `aiohttp`/`httpx` async, never `requests`. base64 decode of a
  small body is cheap and CPU-only; a very large body could be offloaded, but at these sizes inline
  is fine (note the R3 `max_content_bytes` guard covers the memory dimension).
- **Session lifecycle** — a per-call session leaks connections; reuse one session (injected) and
  close it in `cli.main`'s `finally`.
- **Encoding drift vs. `mock_api`** — the mock **must** emit the same base64 convention or eval/
  local runs diverge from real. Keep the encode/decode helpers shared or mirrored, and test both.

---

## 7. Definition of done

- [ ] `tests/test_client.py` written first (fake session, no network); failing vs. a stub.
- [ ] `crawler/client.py` implements `fetch_url`: async GET, params-encoded url, JSON parse,
      base64-decode body to bytes, null preserved, headers passed through.
- [ ] Satisfies R2's duck-typed `fetch` — usable directly as the injected callable.
- [ ] Transport errors propagate (R2 handles them); no retry/classification here.
- [ ] `mock_api.py` mirrors the same wire shape / base64 convention (cross-checked).
- [ ] `logging.getLogger(__name__)`; no secrets logged.
- [ ] Gemini review (`consult_gemini_with_files` on `client.py` + `test_client.py`) — focus:
      no blocking IO, single URL-encode, base64 correctness, header pass-through, session lifecycle.
- [ ] README assumptions note the base64 wire-format decision; `PROGRESS.md` updated; permission
      requested before commit.

---

## 8. Delegation (build session)

Per `CLAUDE.md`, ReAct throughout:
1. **test-author subagent** — writes `tests/test_client.py` from §4 with a fake session. Does not
   write `client.py`.
2. **implementer subagent** — writes `crawler/client.py` to green the tests without editing them.
3. **Gemini review** — `consult_gemini_with_files` with the §7 focus list; address findings.
4. Surface findings → **ask permission** → commit ("R2b: live endpoint adapter + base64 body
   decode, test-first") → update `PROGRESS.md`.

> Cross-section note: `client.fetch_url` is the concrete `fetch` R5's `build_dependencies` wires in
> for real runs; `mock_api` is wired for local/eval. R2's `fetch_with_retry` wraps whichever is
> injected — the adapter never knows about retries, and R2 never knows about HTTP.
