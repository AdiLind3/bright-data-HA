# Findings & Implementation Plan — Web Crawler Take-Home

## 1. What the assignment actually asks for

Build a **site crawler from scratch** (Python). It takes one **seed URL**, discovers
links, walks the whole site, and downloads four content types — HTML, images, videos,
PDFs — into type-separated folders. Every fetch goes through **one given black-box
HTTP endpoint** (`GET /fetch?url=...`) that returns `{ statusCode, headers, body }`.
We do **not** implement that endpoint; we code against its interface and build our own
mock to test.

The graded core is **failure handling**: the endpoint deliberately returns 404 / 403 /
429 / 500, and the *same URL can return different codes on different tries*. The crawler
must reason about which failures are permanent vs. transient, never overwhelm the API,
never fetch/save the same URL twice, stay on the seed's domain, and log progress.

## 2. Decisions we locked (the 7 ambiguities, resolved)

| # | Question | Decision |
|---|----------|----------|
| 1 | Language | **Python** (JD mentions Python & .NET; TS signature treated as a generic interface → `async def fetch_url`). |
| 2 | The mock endpoint is fictional | **We build our own mock** (`mock_api.py`) + tests. |
| 3 | Stopping condition | Frontier-empty termination **+ configurable `max_depth`** as a safety bound. |
| 4 | "Same domain" | **Exact host match** (lowercased). Any path under that host is in-scope. `example.com` ≠ `www.example.com` unless equal. Match on **host, not path prefix**. |
| 5 | Off-domain assets | **Not fetched.** Only same-domain assets are downloaded. |
| 6 | "Never visit twice" | Dedup on the **normalized URL**: lowercase host, **strip fragment (`#…`)**, keep query, leave trailing slash as-is. |
| 7 | Concurrency & rate | **Async (not threads)**, ~5 worker coroutines pulling from one `asyncio.Queue`. **Global back-pressure on 429** (a shared `pause_until` slows *all* workers), **per-request capped backoff on 500**. |
| 8 | Redirects (`Location` / 3xx) | **Out of scope.** The given status set is 200/404/429/403/500 — no 3xx. We do not follow redirects; state this explicitly so it reads as a decision, not an oversight. `Location` in the headers example is noted and ignored. |

**Why global back-pressure for 429:** the 429 message is *"you're going too fast"* —
a statement about the crawler's aggregate rate, not the one unlucky request. Requeuing a
single URL while the other workers keep hammering doesn't reduce the thing 429 complains
about. One shared `pause_until` timestamp fixes the actual variable and directly satisfies
the graded "don't overwhelm the API" requirement.

## 3. Architecture (single-frontier + content-routing)

```
crawler/
├── cli.py          # entry: parse seed, max_depth, workers, out_dir → run()
├── crawler.py      # orchestration: frontier, worker pool, termination
├── fetcher.py      # fetch_with_retry() — retry/backoff state machine
├── mock_api.py     # our stub of the black-box endpoint (for tests/local runs)
├── urls.py         # normalize(), same_domain() — pure functions (dedup core)
├── content.py      # classify by Content-Type → processor + extension
├── processors.py   # html / image / video / pdf: save file + extract metadata
├── manifest.py     # accumulate records, write manifest.json once at the end
└── state.py        # visited set + shared pause_until (global back-pressure)
tests/
├── test_urls.py    # normalization + domain matching   (highest-value)
└── test_fetcher.py # retry classification against a fake fetch
```

**One frontier holds every URL** — pages and assets alike. What makes an asset an asset
is the `Content-Type` discovered *after* fetching; only HTML responses feed new links back
into the frontier. That single-queue + content-routing model is what keeps the code small.

**One URL's journey:** dequeue `(url, depth)` → `fetch_with_retry` → classify by
`Content-Type` → route to processor → save file + record metadata → if HTML, extract links,
then for each: normalize → same-domain? → unvisited? → `depth+1 ≤ max_depth`? → add to
visited **and** enqueue together → `task_done()`. Terminate on `queue.join()`.

## 4. The five decisions that carry the whole thing

1. **Check `visited` at enqueue time, not dequeue time** — else the same URL sits in the
   queue N times before any worker sees it. Most common crawler bug.
2. **Normalized URL is the single dedup key, produced by one `normalize()` function** used
   everywhere (visited-check and domain-check both run on its output).
3. **Route by `Content-Type`; derive extension from it** — the spec warns the URL extension
   can lie. Fall back to URL extension only if the header is missing/generic.
4. **Filename = sanitized-name + short-URL-hash + extension**, with the manifest mapping it
   back to the source URL → solves collisions *and* traceability in one move.
5. **Retry inline inside `fetch_with_retry`:** `200`→return; `404`/`403`→permanent, no retry;
   `429`→set global `pause_until` (honor `Retry-After`, else capped backoff), sleep, retry
   same URL; `500`→per-request capped backoff **with jitter**, ~4 attempts, then mark failed.

**The asyncio pitfall:** the visited set needs **no lock** *only if* check-and-add stays
synchronous (never `await` between `if url not in visited` and `visited.add(url)`). `await`
after the add is fine. This is why asyncio is the right call (no lock ceremony) and the one
place it can still bite.

**Blocking-parser trap:** Pillow / pypdf / video-metadata are blocking. Call them via
`asyncio.to_thread(...)` or they freeze the event loop and silently collapse concurrency to 1.

## 5. Implementation plan (phased — build in this order)

- **Phase 0 — Scaffolding.** Repo layout, `pyproject`/deps, `mock_api.py` returning
  deterministic 200s + injectable 404/403/429/500. Nothing else runs without this.
  **Also lock the deliverables mechanics up front** (they are the easiest points to lose):
  decide *how* Claude Code transcripts get exported to `ai-transcripts/` (e.g. `/export` per
  session, or copy from the session dir) and start it from session one; create `AI_WORKLOG.md`
  and `PROGRESS.md` now and treat both as living files updated as work happens, not Phase-6
  afterthoughts.
- **Phase 1 — Pure core (test-first).** `urls.normalize()` + `urls.same_domain()`. These are
  pure functions and the graded dedup core — write `test_urls.py` first.
- **Phase 2 — Fetcher (test-first).** `fetch_with_retry()` retry state machine against a fake
  fetch that scripts status sequences. Write `test_fetcher.py` first.
- **Phase 3 — Processors + content routing.** Four small save+extract functions; classify by
  `Content-Type`. Offload blocking parsers to threads. **Metadata extraction must degrade
  gracefully:** Pillow/pypdf/ffprobe need real bytes, but the mock returns synthetic content,
  so extraction can fail — catch per-processor, record the field as `null` in the manifest,
  and never let a bad parse kill the URL (ties into the resilience requirement). Assume real
  bytes at runtime; assume nothing from the mock.
- **Phase 4 — Orchestration.** Frontier, worker pool, visited set, global `pause_until`,
  termination via `queue.join()`.
- **Phase 5 — Manifest + logging + CLI.** Accumulate records, write JSON once at the end,
  progress logging, arg parsing.
- **Phase 6 — Deliverables.** README (approach, assumptions, "what I'd add with more time"),
  `AI_WORKLOG.md`, commit the transcripts.

## 6. Testing plan (proportionate — it's a take-home, not a product)

Highest value → lowest:

1. **URL normalization & domain matching** (`test_urls.py`) — pure functions, tricky branches,
   the dedup guarantee. Cases: fragment stripping, trailing-slash distinction, host casing,
   subdomain rejection, query preserved.
2. **Retry classification** (`test_fetcher.py`) — feed scripted status sequences to a fake
   fetch; assert 404/403 → no retry, 429 → pause set + retried, 500 → capped attempts then fail.
3. **Content-Type routing** — a `.png` URL served as `text/html` routes to the HTML processor
   (the spec's explicit "extension can lie" case).

Skip: full end-to-end crawl-loop tests, coverage targets. A couple of sharp tests on the
graded logic beats broad shallow coverage.

## 7. Dependencies

`aiohttp` **or** `httpx` (async fetch) · `beautifulsoup4` + `lxml` (links/title) ·
`Pillow` (image dimensions) · `pypdf` (PDF pages/title) · `pymediainfo` or an `ffprobe`
call (video duration). Each blocking library offloaded via `asyncio.to_thread`.
