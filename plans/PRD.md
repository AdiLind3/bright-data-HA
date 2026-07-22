# PRD — Web Crawler Take-Home

_Implementation-facing spec. Consolidates the settled decisions from `REQUIREMENTS.md`,
`FINDINGS_AND_PLAN.md`, and `BEST_PRACTICES.md` into one authoritative "what we build and how we
know it's done." **No new decisions here** — every choice traces back to those files. Every
later `PLAN_<section>.md` deep-dive points back to this document._

---

## 1. Problem statement

Build a **site crawler from scratch** (Python 3.13, async). Given one **seed URL**, it discovers
links, walks the whole site staying on the seed's domain, and downloads four content types —
HTML, images, videos, PDFs — into type-separated folders, recording one metadata field per file
in a `manifest.json`. Every fetch goes through **one black-box HTTP endpoint**
(`GET /fetch?url=...` → `{ statusCode, headers, body }`) that we do **not** implement; we code
against its interface and ship our own `mock_api.py` for tests and local runs.

The **graded core is failure handling**: the endpoint deliberately returns 404/403/429/500, and
the *same URL can return different codes across attempts*. The crawler must classify permanent vs.
transient failures, never overwhelm the API, never fetch/save a URL twice, stay on-domain, and log
progress. Transient failures must never crash the run.

---

## 2. Scope

### In scope (build)
- Async crawl from a seed URL, following discovered links, bounded to the seed's exact host.
- Dedup on a single normalized-URL key; save each URL's content at most once.
- Fetch via the mock endpoint with a retry/back-pressure state machine.
- Save four content types into `output/{html,images,videos,pdfs}/` with collision-safe names.
- One metadata field per type → `manifest.json` (with source-URL traceability).
- Bounded concurrency (~5 workers) + global 429 back-pressure.
- Per-URL resilience (one bad page/parser never kills the run), logging, CLI.
- A configurable `max_depth` safety bound.
- A **live endpoint adapter** (`client.py`) that talks to the real `GET /fetch?url=` service,
  so the crawler runs "as if the endpoint is live" — the mock is a swap-in of the same shape.
- **SQLite write-through persistence** (stdlib `sqlite3`, a local file) recording
  visited/pending/failed(+reason)/metadata — the assignment's recommended DB. The in-memory
  `visited` set remains the synchronous dedup gate; SQLite is an audit/persistence layer only.
- Deliverables: README, `AI_WORKLOG.md`, committed transcripts under `ai-transcripts/`.

### Out of scope (YAGNI — README "future work" only, do **not** build)
- Resumability, Redis or any distributed queue, a second queue decoupling download from
  processing (over-engineering at ~5 workers; the scale-out path, README future work only).
- A Docker container for SQLite (it is embedded — a container adds nothing); an app Dockerfile
  and a server DB (Postgres/Redis) are future work, not this pass.
- Token bucket, circuit breaker, proxy rotation, fingerprinting.
- robots.txt, politeness delays beyond back-pressure, content-hash dedup.
- Redirect (3xx / `Location`) following — the given status set has no 3xx; documented as a
  deliberate non-choice, not an oversight.
- Any config framework beyond a handful of CLI args.

---

## 3. Module contract (one responsibility per file)

Per `FINDINGS_AND_PLAN.md` §3. Single Responsibility is the design rule; Dependency Inversion
means the fetcher depends on a `fetch_url` interface so the mock and real endpoint are swappable.

| File | Single responsibility |
|------|-----------------------|
| `cli.py` | Parse `seed`, `max_depth`, `workers`, `out_dir`; call `run()`. |
| `crawler.py` | Orchestration: frontier, worker pool, termination. |
| `fetcher.py` | `fetch_with_retry()` — the retry/backoff state machine. |
| `client.py` | Live-endpoint adapter: `GET /fetch?url=` → raw `{statusCode, headers, body}` mapping (body base64-decoded to bytes). The concrete `fetch` wired in for real runs. |
| `mock_api.py` | Our stub of the black-box endpoint (deterministic 200s + injectable failures) — **same wire shape** as `client.py` (same base64 body convention), so real and mock are swap-in identical. |
| `store.py` | SQLite write-through persistence (visited/pending/failed/metadata); all writes via `asyncio.to_thread`. Never the dedup gate. |
| `urls.py` | `normalize()` + `same_domain()` — pure functions, the dedup core. |
| `content.py` | Classify a response → (type, extension) via the layered chain (header → extension → magic-byte sniff → `other`). |
| `processors.py` | html/image/video/pdf: save file + extract the one metadata field; register `other` assets for the LLM pass. |
| `llm_fallback.py` | Batch-classify the accumulated `other` pile in one few-shot `google-genai` call; relabel + re-extract locally. Feature-flagged, degrades gracefully. |
| `manifest.py` | Accumulate records; write `manifest.json` once at the end. |
| `models.py` | Shared dataclasses (`ManifestRecord`, `OtherDescriptor`) — one definition, DRY across R3/R4/R5. |
| `state.py` | Visited set + shared `pause_until` (global back-pressure) + filename disambiguation registry (used-slugs) + pending `other` descriptors. |
| `tests/test_urls.py` | Normalization + domain matching (highest value). |
| `tests/test_fetcher.py` | Retry classification against a fake fetch. |

Dependency direction: `cli → crawler → {fetcher, content, processors, manifest, state, store, urls}`;
`fetcher → {state, urls}`; `crawler/store` write-through from the worker loop; `cli` constructs the
concrete `fetch` (`client.py` or `mock_api.py`); pure `urls` depends on nothing.

---

## 4. Status → decision map (the single retry policy — one source of truth)

Lives in `fetcher.py`, used nowhere else. Per `FINDINGS_AND_PLAN.md` §4.5 and confirmed by
`BEST_PRACTICES.md`.

| statusCode | Classification | Action |
|-----------:|----------------|--------|
| `200` | success | Return body + headers. |
| `404` | permanent | No retry. Mark failed, move on. |
| `403` | permanent | No retry. Mark failed, move on. |
| `429` | rate-limited (aggregate) | Set global `pause_until` (honor `Retry-After`, else capped exponential backoff); sleep; retry the **same** URL. Does **not** count against the URL's failure budget. |
| `500` | transient (local) | Per-request capped exponential backoff **with jitter**, ~4 attempts; then mark failed. |

- **Cap** backoff at 30–60s. **Honor `Retry-After`** whenever present.
- **429 is global**: one shared `pause_until` timestamp slows *all* workers — that is what
  "don't overwhelm the API" grades. 500 is local to the one request.
- Any exception / exhausted attempts → return a failed result; the crawler logs and continues.

---

## 5. URL normalization & dedup rules (the single dedup key)

One `normalize()` function is the *only* dedup key, used by both the visited-check and the
domain-check. Per decisions #4 and #6.

- **Lowercase the host.** Scheme lowercased too.
- **Strip the fragment** (`#…`).
- **Keep the query string** (distinct queries are distinct resources).
- **Leave the trailing slash as-is** (`/a` and `/a/` are distinct — do not collapse).
- `same_domain(url, seed)` = **exact host match** (lowercased) on normalized URLs.
  `example.com` ≠ `www.example.com` unless equal. Match on **host, not path prefix**.
- Off-domain assets are **not fetched**.

Dedup guarantee: check `visited` and add to it **synchronously at enqueue time** (never between
`if url not in visited` and `visited.add(url)` is there an `await`); enqueue and mark visited
together.

---

## 6. Content routing, filenames & manifest schema

### Routing (`content.py`) — layered, fetch-once/classify-many
The endpoint is hit **once** per URL; classification then works on the already-downloaded bytes
through a layered chain (never a re-fetch):
1. **`Content-Type` header** (params like `; charset=utf-8` stripped) — primary. Not the URL
   extension: the spec warns the extension can lie. A `.png` served as `text/html` → HTML.
2. **URL extension** — fallback when the header is missing/generic (`application/octet-stream`).
3. **Magic-byte sniff** (`filetype`, pure-python — no libmagic system dep) — catches a header
   *and* extension that both lie.
4. → **`other`**: saved raw, and its small descriptor is queued for the batched LLM pass below.

### `other`-bucket LLM fallback (`llm_fallback.py`) — optional, batched, cost-aware
Assets that fall through to `other` accumulate as tiny descriptors (url, headers, ext, magic
signature, leading bytes, size, saved path — **not** the full bytes; those live on disk). At a
threshold (and once at end-of-run) **one** few-shot `google-genai` call with a structured JSON
schema classifies the whole batch; files relabeled ≠ `other` are moved into their type folder and
re-extracted locally. **Feature-flagged and fully graceful:** off unless enabled and an API key is
present; on disable/no-key/error the assets simply remain `other` (logged) — the core crawl is
correct without it. The four graded types are unchanged; this only rescues mislabeled `other`s.

### Filenames (collision-safe **and** human-readable — no opaque hashes)
The filename is a **sanitized slug of the full normalized URL** (host + path + query), so a human
scanning the folder can find the file they want. No hash — a hash is meaningless to a reader and
throws away the traceability we get for free from the URL itself.

- **Rule:** take the normalized URL, drop the scheme, replace path separators and unsafe
  characters (`/ ? & = : # % <space>` etc.) with `_`, collapse repeats, and append the
  Content-Type-derived extension. Save under the type folder.
  - `https://example.com/blog/logo.png` → `images/example.com_blog_logo.png`
  - `https://example.com/products?id=42` (served `text/html`) → `html/example.com_products_id=42.html`
  - `https://example.com/` → `html/example.com_index.html` (empty path → `index`).
- **Collision-safety:** because the normalized URL is our unique dedup key, two *different* URLs
  almost always sanitize to different names. If sanitization ever maps two distinct URLs to the
  same slug (e.g. punctuation-only differences), append a short numeric disambiguator
  (`-2`, `-3`, …) tracked in `state.py` — readability first, uniqueness guaranteed.
- **Length guard:** cap the slug (e.g. 150 chars) to stay under filesystem limits; the manifest
  still holds the full source URL, so nothing is lost.

The manifest's `path` + `url` fields keep the file ↔ source-URL mapping explicit regardless.

### Per-type metadata (one field set each; degrade to `null` on parse failure)
| Type | Fields recorded |
|------|-----------------|
| HTML | `title`, `link_count` |
| Image | `width`, `height`, `size_bytes` |
| Video | `size_bytes`, `duration` (if available) |
| PDF | `page_count`, `title` (if present) |

Metadata extraction runs blocking libraries (Pillow, pypdf, ffprobe/pymediainfo) via
`asyncio.to_thread`. Because the mock returns synthetic bytes, extraction **may** fail — catch
per-processor, record the field as `null`, and never let a bad parse kill the URL.

### `manifest.json` record (per saved file)
```jsonc
{
  "url": "<source URL>",
  "normalized_url": "<dedup key>",
  "type": "html | image | video | pdf",
  "path": "output/<type>/<filename>",
  "status": "saved | failed",
  "content_type": "<header value>",
  "size_bytes": 12345,
  "metadata": { /* the per-type fields above, values may be null */ }
}
```
Written **once at the end** of the run (not incrementally). The record set is **derived from
`store.py` (SQLite)** — the persistent source of truth — so the manifest and the DB never disagree;
the in-memory records list is a convenience mirror, not a second source (DRY).

---

## 7. Concurrency & termination model

- One `asyncio.Queue` frontier holds every URL (pages and assets alike). What makes an asset an
  asset is the discovered `Content-Type`; only HTML responses feed new links back in.
- ~5 worker coroutines pull `(url, depth)`; `asyncio.gather` runs them.
- Global back-pressure via shared `pause_until` in `state.py` (429 affects all workers).
- Match **every** `queue.get()` with `task_done()`; terminate on `queue.join()` (frontier drained).
- `max_depth` bounds enqueue: only enqueue links where `depth + 1 <= max_depth`.
- **Write-through persistence** (`store.py`, via `asyncio.to_thread`, off the hot path): on enqueue
  → upsert `status='pending'`; after `process`/failure → update `saved`/`failed(+reason)` + metadata.
  This is an audit write **after** the synchronous visited check-and-add — never inside it.

**One URL's journey:** dequeue `(url, depth)` → `fetch_with_retry` → classify by `Content-Type`
→ route to processor → save + record → if HTML: extract links, for each normalize → same-domain?
→ unvisited? → within depth? → add-to-visited **and** enqueue together → `task_done()`.

---

## 8. Acceptance criteria (every graded requirement → a checkable outcome)

| # | Requirement (tag) | Acceptance criterion |
|---|-------------------|----------------------|
| A1 | Seed + follow links (M) | Given a seed, crawler enqueues and fetches links discovered in HTML. |
| A2 | Stay on domain (M) | Off-host links are never fetched; `same_domain` rejects subdomains. |
| A3 | Never visit twice (M) | Each normalized URL is fetched at most once, even if linked N times. |
| A4 | Dedup saves (M) | Each normalized URL's content is saved at most once. |
| A5 | Save 4 types (M) | HTML/image/video/PDF land in their type folders with collision-safe names. |
| A6 | Retry logic (M, graded) | 404/403 → no retry; 429 → global pause + retry; 500 → capped attempts then fail. |
| A7 | Don't overwhelm API (M) | 429 sets a shared `pause_until` that slows all workers; concurrency bounded. |
| A8 | Per-type manifest (Mp) | `manifest.json` records the §6 field set per file; failed extraction → `null`. |
| A9 | Logging/progress (Mp) | Run emits progress via the `logging` module (per-URL outcome + summary). |
| A10 | Resilience (S/M) | One bad page or parser exception is logged; the run continues to completion. |
| A11 | Content-Type lies (S) | A `.png` served as `text/html` routes to the HTML processor. |
| A12 | Tests on core (S) | `test_urls.py` + `test_fetcher.py` pass, written test-first. |
| A13 | Deliverables (M) | README, `AI_WORKLOG.md`, and `ai-transcripts/` are present and committed. |
| A14 | Eval vs. ground truth (S) | Over a fixture site, our crawler's discovered on-domain URL set + per-type classification match the independent oracle's (§9b). |
| A15 | LLM fallback graceful (S) | With `--llm-fallback` off / no API key / call error, `other` assets remain saved+labeled `other`, no crash; when on, a batch of `other`s is classified in one call and relabeled files move to their type folder. |
| A16 | SQLite persistence (Mp) | visited/pending/failed(+reason)/metadata are persisted to `crawler.db` via `asyncio.to_thread`; the dedup gate remains the in-memory `visited` set (no DB call between the check and the add). |
| A17 | Manifest derives from DB (S) | `manifest.json` is built from the `store` rows; the DB and manifest agree on counts and per-URL status. |

---

## 9. Test matrix

### 9a. Unit tests (proportionate — sharp tests on graded logic)

| Suite | Cases | Covers |
|-------|-------|--------|
| `test_urls.py` | fragment stripped; trailing-slash distinction preserved; host casing normalized; subdomain rejected by `same_domain`; query preserved | A2, A3, A4 |
| `test_fetcher.py` | 404 → no retry; 403 → no retry; 429 → `pause_until` set + URL retried (honors `Retry-After`); 500 → capped attempts (~4) then failed; 200 → returned | A6, A7 |
| `test_content` (routing) | `.png` URL with `text/html` header → HTML processor; missing Content-Type → URL-extension fallback | A11, A5 |
| `test_filenames` | two pages' `logo.png` → distinct readable slugs; slug-collision → numeric suffix; empty path → `index` | A5 |

**Skip:** coverage targets. Sharp tests on graded logic beat broad shallow coverage.

### 9b. Evaluation set — ground truth via a classic scraper (independent oracle)

To avoid grading the crawler against our own hand-written expected sets, we build the expected
result **independently** with a mature, classic scraping package and diff our output against it.

- **Fixtures:** a small static site under `tests/fixtures/site/` — a handful of interlinked HTML
  pages plus image/video/PDF assets, with a **known link graph** that deliberately includes the
  tricky cases: an off-domain link (must be excluded), a duplicate link to the same page (dedup),
  a `.png` URL served as HTML (Content-Type-lies), and an asset with no extension.
- **Oracle:** a classic scraper (**Scrapy** as the canonical choice; a lightweight
  `requests` + `beautifulsoup4` walker is an acceptable simpler oracle) crawls the fixture site —
  served over a throwaway `http.server` on localhost — and emits the ground-truth inventory:
  the set of reachable **on-domain** URLs and each asset's expected type.
- **Comparison (`test_eval.py`):** run our crawler over the same fixtures (the mock serves the
  fixture bytes), then assert:
  - discovered on-domain URL set **==** oracle's reachable on-domain set (validates link
    extraction + `same_domain` + dedup end-to-end, independently of our own `urls.py`);
  - no off-domain URL was fetched;
  - per-URL content **type** classification matches the oracle's.
- **Boundary / YAGNI:** the classic scraper is a **dev/test-only** oracle — it is **not** a
  runtime dependency of the crawler and never imported by shipped code. This does not contradict
  the "build from scratch / no Scrapy in the crawler" rule (`BEST_PRACTICES.md`): Scrapy here is
  a test measuring instrument, not part of the solution. Keep the fixture site small and the
  comparison focused — this is an evaluation harness, not a second crawler.

---

## 10. Dependencies

**Runtime:** `aiohttp` **or** `httpx` (async fetch) · `beautifulsoup4` + `lxml` (links/title) ·
`Pillow` (image dimensions) · `pypdf` (PDF pages/title) · `pymediainfo` or an `ffprobe` call
(video duration) · `filetype` (pure-python magic-byte sniff) · `google-genai` (optional, only for
the feature-flagged `other`-batch LLM fallback; not the deprecated `google-generativeai`). Every
blocking library is offloaded via `asyncio.to_thread`. The crawl is fully functional with the LLM
fallback disabled — `google-genai` and an API key are only needed when `--llm-fallback` is on.

**Persistence:** `sqlite3` (stdlib — no external dependency, no Docker). A local `crawler.db` file.

**Wire-format assumption (`client.py`):** the spec's `body: Buffer | null` cannot travel as raw
bytes inside a JSON envelope, so we assume **binary payloads arrive base64-encoded** and the
adapter base64-decodes `body` into `bytes` (`null` preserved). `mock_api.py` emits the same
convention. This is documented as an assumption in the README; if the live endpoint uses a different
encoding, only `client.py` changes — nothing downstream.

**Dev/test only (not shipped in the crawler):** `pytest`, `pytest-asyncio`, and the §9b oracle
scraper (`scrapy`, or `requests` + `beautifulsoup4` if kept lightweight). Isolated as a test
extra so the crawler's runtime dependency set stays "from scratch."

---

## 11. Traps to guard (from FINDINGS §4 + BEST_PRACTICES)

- No `await` between the visited check and the visited add (keep check-and-add synchronous).
- No blocking IO in a coroutine — `aiohttp`/`httpx`, `asyncio.sleep`, `asyncio.to_thread` only.
- Every `queue.get()` matched by `task_done()`, or `queue.join()` hangs forever.
- One `normalize()` is the only dedup key; one status→decision map is the only retry policy.
- Metadata extraction degrades to `null`; never crashes the URL.
- **The in-memory `visited` set stays the synchronous dedup gate; SQLite is write-through only.**
  Never route the visited check-and-add through an `await`ed DB call — it reintroduces the
  duplicate-fetch race. `sqlite3` is blocking → **every** `store` call goes via `asyncio.to_thread`,
  and a DB write failure is logged and swallowed (never crashes a URL).
