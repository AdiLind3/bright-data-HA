# PROGRESS — Web Crawler

_Last updated: 2026-07-22 · Current phase: R4 (crawler orchestration + SQLite store + CLI) implemented + Gemini-reviewed (2 passes), UNCOMMITTED_

## Current state (one paragraph)
**R0-R3 are committed to `main`** (R3a/R3b are `9670f81`/`aedc83a`; PROGRESS.md was stale about this).
**R4 (the full scope: `crawler.py` + `store.py` + `cli.py`/`manifest.py`/`__main__.py`) is now fully
implemented, test-first, and Gemini-reviewed across two passes — all findings addressed — but NOT yet
committed** (awaiting permission). New: `crawler/crawler.py` (bounded worker pool over one
`asyncio.Queue`, the synchronous visited check-and-add, global 429 pause honored via a re-checking
wait loop, end-of-run LLM drain), `crawler/store.py` (SQLite write-through: `urls`+`metadata` tables +
a `records` view for the harness; every write via `asyncio.to_thread`, swallowed on failure),
`crawler/manifest.py` (derives `manifest.json` from the in-memory records, paths relative to
`--out-dir`), `crawler/cli.py`+`crawler/__main__.py` (`python -m crawler.cli`, one shared
`httpx.AsyncClient` for the whole crawl), and `crawler/client.py` gained `fetch_direct` (plain-HTTP
adapter for the fixture server, base64-body-shaped like `mock_api` so `fetch_with_retry`'s own decode
stays the only decode). `crawler/state.py` gained `visited: set[str]`.
**Two R3 prerequisite fixes were required and made test-first**, each its own subagent pair: (1)
`content.classify` — an HTML-body-sniff override so a lying binary `Content-Type` (e.g. `image/jpeg`
on an HTML body) still classifies `html` (the `header_lie.jpg` e2e case); (2) `processors._video_meta`
— an `mvhd`-box duration fallback matching the oracle's own fallback, for synthetic MP4 fixtures
`pymediainfo` can't read. The Axis-1 oracle/harness tension was resolved by **fixing the oracle**
(`on_domain_urls` now excludes error routes, saved-only) per your decision.
**Full suite: 125 passed, 0 failed** — all 5 `test_eval.py` e2e tests now green (previously 4 red on
`No module named crawler.cli`).
**Gemini review, pass 1**: 2 Major (no shared HTTP session across a crawl; worker always called
`store.mark_saved` even when `process()` itself reported `status="failed"`, causing DB/manifest
drift), 2 Minor (429 wait didn't re-check after an extended pause; `store._read_records_sync` could
leak `row_factory=sqlite3.Row` on a mid-query exception), 1 Nit (JSON decode not off-thread in the
pre-existing `fetch_url`, left as a follow-up, out of R4 scope). **Pass 2** (test-first fixes for all
4): verified FIXED, no new issues, verdict SHIP.

## Done
- [x] Planning docs (requirements / findings / PRD / roadmap / R1-R5 deep dives) — committed
- [x] R0 scaffolding + `mock_api.py` — committed (`00422fc`)
- [x] R1 `urls.py` (`normalize` + `same_domain`), 20 tests — committed (`77851bc`)
- [x] R2 `fetcher.py` + `state.py` state machine, test-first — committed (`6e48fe0`)
- [x] e2e black-box harness + fixture site — committed (`eef0ba6`)
- [x] R2 429 back-pressure cap (`max_backpressure_attempts`) + tests — committed (`8b8d103`)
- [x] R2b `client.py` live-endpoint adapter + 11 tests — committed (`a15adce`)
- [x] R3 tests-first (28 tests + fixtures) + implementation + Gemini review + findings addressed
      — committed (`9670f81`, `aedc83a`)
- [x] R4 plan approved (`~/.claude/plans/role-you-are-a-compressed-llama.md`)
- [x] R4 tests-first (crawler/state/store/cli, ~34 new tests) + implementation + 2 Gemini review
      passes + findings addressed — **uncommitted**, full suite green (125/125)

## In progress
- [ ] Commit R4 (awaiting permission), split by concern:
      `R3-prereq: header-lie classify fix`, `R3-prereq: video mvhd duration fallback`,
      `R4a crawler orchestration + dedup/termination`, `R4b SQLite write-through store`,
      `R4c CLI + entrypoint + manifest + feature flag + oracle fix`, plus the small
      cli/crawler/store review-fix diffs folded into their respective splits.

## Next step
- On permission: stage + commit the R4 splits above, then start **R5** (whatever remains beyond the
  full-R4 scope already pulled forward here — check `plans/PLAN_R5_manifest_cli.md` for anything not
  already covered: `--llm-fallback` end-to-end smoke test, README/AI_WORKLOG deliverables per A13).

## Open questions / decisions pending
- Transcript export mechanism for Claude Code sessions not yet chosen (decide before R6).
- Manifest: serialize `links` per HTML record or just `link_count`? — currently just `link_count`
  (matches `ManifestRecord.to_dict()`); revisit only if a future axis needs raw links.
- Nit from Gemini pass 1 (JSON decode not off-thread in `client.fetch_url`) — pre-existing R2b code,
  not touched; consider as a small follow-up, not blocking.
