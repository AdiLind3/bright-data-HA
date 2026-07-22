# PROGRESS — Web Crawler

_Last updated: 2026-07-22 · Current phase: R2 reviewed clean — ready for user to commit_

## Current state (one paragraph)
**R0, R1, and R2 are all implemented, green on Python 3.13, and passed independent section-5 Gemini
reviews** (uncommitted, awaiting the user's own commits). R0: the `crawler/` package,
`crawler/mock_api.py` (injectable endpoint stub), `tests/`, `pyproject.toml`, deliverables. R1:
`crawler/urls.py` (`normalize` + `same_domain`) greened by 20 tests. **R2 (the graded heart):
`crawler/fetcher.py` — `fetch_with_retry` state machine (200 return; 404/403 permanent; 429 global
back-pressure honoring Retry-After; 500 capped exponential backoff + jitter, ~4 attempts; transport
errors transient) plus the minimal `crawler/state.py` (`pause_until` + `advance_pause`).** Built
test-first: a test-author subagent wrote 18 tests in `tests/test_fetcher.py` (scripted fake fetch +
injected clock/rng), then a separate implementer subagent greened them without editing them.
`pytest-asyncio` installed; full suite is 38 passing. Gemini review returned 3 findings (200-None-body
crash guard, 429/500-budget decoupling, negative-sleep clamp) — all addressed; re-run green.

## Done
- [x] Requirements / findings / best-practices / planning prompt / CLAUDE.md (§7) — uncommitted
- [x] Phase 1 roadmap `plans/PLAN_ROADMAP.md` (approved) — uncommitted
- [x] RP — PRD `plans/PRD.md` (consolidated spec, incl. filename + eval-oracle updates) — uncommitted
- [x] Deep dives R1-R5 (`PLAN_R1_urls` ... `PLAN_R5_manifest_cli`) — uncommitted
- [x] R0+R1 execution plan approved (`~/.claude/plans/ok-we-are-ready-quiet-parrot.md`) — uncommitted
- [x] R0 scaffolding + `mock_api.py` implemented, smoke-green on 3.13, Gemini review clean — uncommitted (user commits)
- [x] R1 `urls.py` (`normalize` + `same_domain`) test-first, 20 tests green, Gemini review clean — uncommitted (user commits)
- [x] R2 `fetcher.py` + `state.py` test-first, 18 tests green, Gemini review clean (3 findings addressed) — uncommitted (user commits)

## In progress
- [ ] R0, R1, and R2 waiting on the **user's commits** (they commit themselves; commands provided).

## Next step
- User commits R0, R1, then R2 (separate logical commits). Then start **R2b** (`client.py` live
  endpoint adapter — the concrete duck-typed `fetch`, base64-decoding the body) per the roadmap.
- `pytest-asyncio` now installed. Full `pip install -e .[dev]` (httpx etc.) still deferred until a
  section needs the runtime libs (R2b/R3).
- Still-unwritten lightweight sub-plans (later): **R6** and the **§9b eval harness**.

## Open questions / decisions pending
- ~~Section-5 review gate blocked (Gemini auth)~~ — **RESOLVED**: API-key auth via gitignored `.env`;
  reviews run through `gemini --skip-trust` from Bash.
- Transcript export mechanism for Claude Code sessions not yet chosen (decide before R6).
- ~~Async HTTP client choice~~ — **RESOLVED: `httpx`** (2026-07-22).
- ~~Empty-path canonical form~~ — **RESOLVED**: `normalize("http://x.com")` -> `http://x.com` (empty path
  preserved, no forced `/`); R3 filename layer maps empty path -> `index`. Locked by an explicit R1 test.
- Manifest: serialize `links` per HTML record or just `link_count`? — decide in R5 review.
