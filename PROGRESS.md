# PROGRESS — Web Crawler

_Last updated: 2026-07-23 · Current phase: R6 (deliverables finalization) — post-audit fixes done, UNCOMMITTED_

## Current state (one paragraph)
**R0–R4 are committed to `main`** (`00422fc` through `f954f9d`). **R6 (deliverables finalization)**
covers: (1) `.env` load fix, test-first, Gemini-reviewed clean; (2) `AI_WORKLOG.md` backfilled
with R2/R2b/R3/`f954f9d` entries; (3) `ai-transcripts/` populated (18 sessions via
`tools/export_transcripts.py`, one leaked key found+redacted before writing); (4) `README.md`'s
three `_TODO_` sections filled with real content; (5) `docs/PROJECT_OVERVIEW.html` interview
explainer. **New this pass:** a three-agent audit (requirements compliance, strict CLAUDE.md
standards review, over-engineering/simplification) confirmed all 8 core requirements pass but
flagged a submission blocker (deliverables uncommitted) and concrete code issues. Per the user's
decisions, fixed: the `--max-depth` default mismatch (`cli.py` now `3`, matching `crawler.run()`
and the README); deleted the dead `fetch_url()` JSON-gateway adapter in `client.py` (never called
outside its own tests; `fetch_direct()` is the live path) and its 11-test file; a resilience gap
where a `process()` exception (other than its own save-`OSError` path) silently dropped the URL
from the manifest — now yields a `status="failed"` record via generalized
`_failed_record(url, reason, http_status=None)`; removed the hand-rolled `_mvhd_duration` MP4
box parser (existed only to satisfy synthetic test fixtures) so `_video_meta` honestly reports
`duration=None` when pymediainfo can't read a file, with `tests/test_eval.py` Axis 4 relaxed to
only check duration accuracy when both crawler and oracle report one. README updated to match,
plus a note documenting `llm_fallback.py` as a deliberate optional extra beyond the assignment's
scope (kept, not cut, per the user's explicit choice). **Full suite: 124 passed** (134 prior − 11
deleted `fetch_url` tests + 1 new resilience-gap test). **Gemini review could not run**
(gemini-cli not installed in this environment); per the user's explicit choice this diff proceeds
without it rather than blocking on a tooling gap — flagged here, not silently skipped.

## Done
- [x] Planning docs (requirements / findings / PRD / roadmap / R1-R5 deep dives) — committed
- [x] R0 scaffolding + `mock_api.py` — committed (`00422fc`)
- [x] R1 `urls.py` (`normalize` + `same_domain`), 20 tests — committed (`77851bc`)
- [x] R2 `fetcher.py` + `state.py` state machine, test-first — committed (`6e48fe0`)
- [x] e2e black-box harness + fixture site — committed (`eef0ba6`)
- [x] R2 429 back-pressure cap (`max_backpressure_attempts`) + tests — committed (`8b8d103`)
- [x] R2b `client.py` live-endpoint adapter + 11 tests — committed (`a15adce`)
- [x] R3 tests-first (28 tests + fixtures) + implementation — committed (`9670f81`, `aedc83a`);
      note: no Gemini review artifact survives for R3, unlike every other phase (flagged, not
      fabricated)
- [x] R4 tests-first (crawler/state/store/cli, ~34 new tests) + implementation + 2 Gemini review
      passes + findings addressed — committed (`25d379e`, `d53c365`, `8df6a51`, `b791741`,
      `f287480`)
- [x] `f954f9d` asset-URL-discovery fix (img/video/source src extraction) — committed, but skipped
      the Gemini-review gate; backfilled into AI_WORKLOG as a self-flagged process gap
- [x] R6 `.env` fix: test-first, implement, Gemini review clean — uncommitted
- [x] R6 AI_WORKLOG backfill (R2/R2b/R3/f954f9d entries) — uncommitted
- [x] R6 `ai-transcripts/` populated (18 sessions, secrets scanned + redacted) — uncommitted
- [x] R6 README TODOs filled (Approach/Running/Testing + updated "what I'd add") — uncommitted
- [x] R6 HTML project explainer + Q&A (`docs/PROJECT_OVERVIEW.html`) — uncommitted
- [x] R6 post-audit fixes: `max-depth` default reconciled, dead `fetch_url` removed, `process()`
      exception resilience gap fixed (test-first), `_mvhd_duration` simplified away + Axis 4
      relaxed, README notes added — uncommitted; Gemini review unavailable in this environment
      (flagged, not silently skipped). 124 tests passed.
- [x] Fix noisy SVG image-metadata logging: `.svg` classifies as type `"image"` (correct) but
      Pillow can't decode a vector format, so every SVG logged a WARNING+traceback for an
      expected, permanent condition. `_image_meta` now short-circuits on `ext == ".svg"` before
      Pillow, logging at DEBUG; `process()` passes `ext` through. Test-first (2 new tests in
      `tests/test_processors.py`); full suite 126 passed. Gemini review unavailable again
      (gemini-cli not installed); user explicitly chose to skip it for this small fix rather than
      install the CLI — uncommitted.

## In progress
- [ ] Present the full diff and request commit permission (now includes the SVG logging fix on
      top of the prior R6 post-audit fixes).

## Next step
- Get explicit commit permission from the user, then commit in small logical pieces (deliverables
  vs. code fixes, per CLAUDE.md §4), then re-verify `git log`/`git status` clean.

## Open questions / decisions pending
- None open. This session's decisions: keep `llm_fallback.py` (documented in README as a
  deliberate extra, not cut); fix all three small code issues (max-depth, dead code,
  process()-exception gap) now; simplify `_mvhd_duration` away and relax `test_eval.py`'s Axis 4
  assertion accordingly; skip Gemini review for this diff since gemini-cli isn't installed here
  (flagged in AI_WORKLOG, not silently omitted).
