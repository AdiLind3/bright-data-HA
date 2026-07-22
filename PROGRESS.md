# PROGRESS — Web Crawler

_Last updated: 2026-07-22 · Current phase: R0-R2b + e2e harness committed to main; R3-R5 to be reimplemented_

## Current state (one paragraph)
**R0, R1, R2, R2b, and the e2e black-box harness are all committed to `main` and green on Python
3.13** (65 passed, 1 known harness bug — see below). Committed core: `crawler/mock_api.py` (R0
injectable endpoint), `crawler/urls.py` (R1 `normalize` + `same_domain`), `crawler/fetcher.py` +
`crawler/state.py` (R2 `fetch_with_retry` state machine, now with a 429 back-pressure cap
`max_backpressure_attempts`), `crawler/client.py` (R2b live-endpoint adapter `fetch_url`). The e2e
evaluation harness (`tests/test_eval.py`, `test_oracle_generator.py`, `test_server_fixture.py`,
`tests/fixtures/`) runs the crawler strictly as an external CLI subprocess against a reference oracle.
**A separate background agent also drafted the R3-R5 application modules (`content`, `processors`,
`crawler`, `store`, `manifest`, `cli`, `__main__`, `models`) — these are UNTRACKED drafts, kept as
reference only; they are to be removed and reimplemented step-by-step through the tests-first
workflow, not committed as-is.**

## Done
- [x] Planning docs (requirements / findings / PRD / roadmap / R1-R5 deep dives) — committed
- [x] R0 scaffolding + `mock_api.py` — committed (`00422fc`)
- [x] R1 `urls.py` (`normalize` + `same_domain`), 20 tests — committed (`77851bc`)
- [x] R2 `fetcher.py` + `state.py` state machine, test-first — committed (`6e48fe0`)
- [x] e2e black-box harness + fixture site — committed (`eef0ba6`)
- [x] R2 429 back-pressure cap (`max_backpressure_attempts`) + tests — committed (`8b8d103`)
- [x] R2b `client.py` live-endpoint adapter + 11 tests — committed (`a15adce`)

## In progress
- [ ] Decide handling of the untracked R3-R5 agent drafts (stash as reference vs delete), then
      reimplement R3 first through the tests-first -> implement -> Gemini review -> commit loop.

## Next step
- Fix the one failing harness test: `test_eval::test_url_discovery_and_domain_boundary`. The oracle
  lists the error endpoints (`/error/404,403,429,500`) as on-domain URLs that must be "saved", but a
  correct crawler does NOT save error responses. Reconcile the oracle/assertion (harness bug), not
  the crawler.
- Then reimplement **R3** (`content.py` classification + `processors.py` save/metadata) test-first.

## Open questions / decisions pending
- Handling of untracked R3-R5 drafts: stash (`git stash -u` recoverable reference) or delete?
- Harness `test_eval` error-URL expectation: should error endpoints count as discovered-but-not-saved
  (fix the assertion) or is the oracle definition of `on_domain_urls` wrong? Decide before R4/R5.
- Transcript export mechanism for Claude Code sessions not yet chosen (decide before R6).
- Manifest: serialize `links` per HTML record or just `link_count`? — decide in R5 review.
