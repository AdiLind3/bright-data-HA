# Project Context (for Gemini review)

**Project:** From-scratch async web crawler (take-home). Given a seed URL, crawl one
domain, download HTML/image/video/PDF into type-separated folders, record per-type
metadata in `manifest.json`.

**Stack:** Python 3.13, asyncio, `httpx` (async fetch), `beautifulsoup4`+`lxml`,
`Pillow`, `pypdf`, `pymediainfo`, `filetype`; stdlib `sqlite3` for write-through
persistence; optional `google-genai` fallback (feature-flagged). Dev: `pytest`,
`pytest-asyncio`.

**Endpoint:** all fetches go through a black-box `GET /fetch?url=` returning
`{statusCode, headers, body}` (body base64-encoded). We do not implement it;
`mock_api.py` is a swap-in stub of the same wire shape.

**Module contract (one responsibility each):** `cli` (args) -> `crawler` (frontier +
worker pool + termination) -> `fetcher` (retry state machine), `client` (live adapter),
`mock_api` (stub), `store` (SQLite write-through), `urls` (normalize + same_domain -
the dedup core), `content` (classify), `processors` (save + metadata), `llm_fallback`
(batch classify `other`), `manifest` (write once), `models` (dataclasses), `state`
(visited set + global `pause_until`).

**Graded core:** the retry/back-pressure state machine (404/403 permanent, 429 global
pause, 500 capped backoff) and never-visit/never-save-twice dedup on one normalized-URL
key. Async traps to watch: no `await` between the visited check and add; blocking
parsers via `asyncio.to_thread`; every `queue.get()` matched by `task_done()`.

**Deliverables:** README, this worklog, committed transcripts under `ai-transcripts/`.
