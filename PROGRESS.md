# PROGRESS — Web Crawler

_Last updated: 2026-07-22 · Current phase: R3 (content/processors/llm_fallback) implemented + reviewed, UNCOMMITTED_

## Current state (one paragraph)
**R0-R2b + the e2e harness are committed to `main`; R3 is now fully implemented, test-first, and
Gemini-reviewed but NOT yet committed** (awaiting permission). R3 added five files:
`crawler/models.py` (`ManifestRecord` + `OtherDescriptor`, the shared DRY home), `crawler/content.py`
(pure `classify` — header -> URL-ext -> `filetype` magic-sniff -> `other`, never raises),
`crawler/processors.py` (`build_filename` + async `process`: route -> save -> extract -> record, every
blocking call via `asyncio.to_thread`, degrade-to-null), `crawler/llm_fallback.py` (batched
`google-genai` `other`-classifier: `describe_other`, `classify_other_batch`, `relabel_and_reextract`;
feature-flagged, degrades to `{}`), and a small `crawler/state.py` extension (`used_slugs`,
`pending_other`). **28 new R3 tests were written first by a test-author subagent** (test_content 9,
test_filenames 6, test_processors 7, test_llm_fallback 6) + tiny fixtures (pixel.png, onepage.pdf,
small.html) — **all 28 green**. Full suite: **90 passed, 4 failed**; the 4 failures are all
`test_eval.py` and are pre-existing (`No module named crawler.cli` — pending the R4/R5 CLI), NOT R3
regressions (verified against the R3-stashed baseline). Gemini (pro) review passed with 1 Critical
(relabel idempotency), 2 Minor (magic-sniff local guard + DRY), 1 Nit — all four addressed.

## Done
- [x] Planning docs (requirements / findings / PRD / roadmap / R1-R5 deep dives) — committed
- [x] R0 scaffolding + `mock_api.py` — committed (`00422fc`)
- [x] R1 `urls.py` (`normalize` + `same_domain`), 20 tests — committed (`77851bc`)
- [x] R2 `fetcher.py` + `state.py` state machine, test-first — committed (`6e48fe0`)
- [x] e2e black-box harness + fixture site — committed (`eef0ba6`)
- [x] R2 429 back-pressure cap (`max_backpressure_attempts`) + tests — committed (`8b8d103`)
- [x] R2b `client.py` live-endpoint adapter + 11 tests — committed (`a15adce`)
- [x] R3 plan approved (`~/.claude/plans/role-you-are-a-serialized-kernighan.md`)
- [x] R3 tests-first (28 tests + fixtures) + implementation + Gemini review + findings addressed
      — **uncommitted**, green (28/28)

## In progress
- [ ] Commit R3 (awaiting permission), split by concern:
      `R3a content+filenames+models`, `R3b processors+metadata+state`, `R3c batched LLM other-classifier`.

## Next step
- On permission: stage + commit the three R3 splits, then start **R4** (`crawler.py` worker loop +
  `store.py` SQLite + `cli.py`) — which also unblocks the 4 pending `test_eval` failures
  (`No module named crawler.cli`).

## Open questions / decisions pending
- Handling of untracked R3-R5 drafts: stash (`git stash -u` recoverable reference) or delete?
- Harness `test_eval` error-URL expectation: should error endpoints count as discovered-but-not-saved
  (fix the assertion) or is the oracle definition of `on_domain_urls` wrong? Decide before R4/R5.
- Transcript export mechanism for Claude Code sessions not yet chosen (decide before R6).
- Manifest: serialize `links` per HTML record or just `link_count`? — decide in R5 review.
