# Best Practices — Researched & What to Adopt

Findings from surveying open-source crawlers and current (2025–2026) retry/back-pressure
guidance. **Bottom line: our design already matches the canonical patterns.** The research
confirmed every core decision and handed us three concrete idioms to lift.

## Reference implementations reviewed

| Source | Verdict | Why |
|--------|---------|-----|
| **"500 Lines or Less" — Web Crawler with asyncio** (co-authored by Guido van Rossum) | **Read it — closest match** | Builds our exact architecture: root URL → fetch → parse links → queue → stop when frontier empty. The reference for coordinating coroutines via `asyncio.Queue`. Skim for shape, don't copy (predates modern `async`/`await`). |
| Queue-worker asyncio skeletons (ScrapingBee, SpyderProxy, Sling Academy) | **Adopt the idiom** | Producer seeds `asyncio.Queue`, N workers pull, `asyncio.gather` runs them. Confirms our worker-pool model. |
| **Scrapy / Crawlee / qCrawl** (full frameworks) | **Name in README, do NOT use** | Heavyweight (fingerprinting, middleware, Playwright, Redis backends). Assignment says *build from scratch*, *"accountable for every line"* — importing a framework defeats the exercise. |
| Redis distributed-queue crawler (Medium) | **README-only** | Solves horizontal scaling across machines. We have one machine, one seed → in-memory queue is correct. Redis is the resumability upgrade, not a need. |

## Idioms to adopt (lift these directly)

1. **Header-first, capped backoff for waits.** Read `Retry-After`; if present, wait that long;
   else use computed exponential backoff. **Cap at 30–60s** so unbounded growth doesn't waste
   time. Slots straight into our global `pause_until`.
2. **Jitter, with a stated reason.** Pure exponential backoff without jitter causes synchronized
   retry storms (thundering herd). One line (`delay * random`) — and naming *why* is exactly
   what a "we read every line" reviewer rewards. At ~5 workers the herd is tiny, but it's free.
3. **Sentinel / `queue.join()` shutdown.** Match every `queue.get()` with `task_done()`; use
   `queue.join()` to detect "all work drained." Miss a `task_done()` and `join()` hangs forever.

## Retry rules — unanimously confirmed

Current guidance (ScrapeOps 2026 playbook and others) states our exact split:

- **Retry** on 408, 425, **429**, and 5xx (incl. **500**), plus connection errors.
- **Never retry** 400, 401, **403**, **404** — these need code/anti-bot fixes, not more attempts.
- **Always honor `Retry-After`** when present.
- **429 deserves more retries than 5xx** → matches our choice that 429 requeues *without*
  counting against the URL's failure budget, while 500 gets a capped 3–5 attempts.

A sourced decision tree even validates our concurrency call: **few clients (<10) → exponential
backoff (jitter optional) is enough**; you only need token-bucket + circuit-breaker at 1000+
concurrency. At 5 workers we're firmly in "backoff + jitter is enough" territory — **do not
build the token bucket.**

## The blocking-IO rule (stated bluntly by multiple sources)

> Never use `requests.get`, `time.sleep`, or any blocking I/O inside an async function — use
> `aiohttp`/`httpx` and `asyncio.sleep`.

This is our Pillow/pypdf trap. Offload every blocking parser via `asyncio.to_thread`.

## What to adopt vs. what to skip — one table

| Practice | Adopt? | Note |
|----------|:------:|------|
| `asyncio.Queue` frontier + N workers | ✅ | Core architecture. |
| `aiohttp`/`httpx` for async fetch | ✅ | Never blocking IO in a coroutine. |
| Retry-After–first, capped exponential backoff | ✅ | Header wins; cap 30–60s. |
| Jitter on backoff | ✅ | Free; prevents retry storms. |
| Global `pause_until` for 429 | ✅ | Slows whole crawler = "don't overwhelm the API." |
| Per-request capped retry for 500 | ✅ | 500 is local to one request. |
| `queue.join()` + `task_done()` termination | ✅ | Clean shutdown. |
| `asyncio.to_thread` for Pillow/pypdf/video | ✅ | Protects the event loop. |
| Scrapy / Crawlee / qCrawl frameworks | ❌ | Defeats "from scratch." Name as a deliberate non-choice. |
| Redis / distributed queue | ❌ | Single machine. README "future work." |
| Token bucket / circuit breaker | ❌ | Over-engineering at 5 workers. |
| Proxy rotation, fingerprinting | ❌ | Irrelevant to a fixed mock endpoint. |

## The README judgment move

Naming Scrapy and Redis as **deliberate non-choices** ("in production I'd reach for Scrapy
rather than reinventing frontier management; for a from-scratch take-home I implemented the
core deliberately") reads as senior judgment rather than ignorance of the ecosystem. Convert
every scope-cut into evidence of judgment in the "what I'd add with more time" section.
