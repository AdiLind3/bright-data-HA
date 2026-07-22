# PROGRESS — Web Crawler

_Last updated: 2026-07-22 · Current phase: R0 + R1 reviewed clean — ready for user to commit_

## Current state (one paragraph)
Planning is done and the R0+R1 plan approved. **R0 and R1 are both implemented, green on Python 3.13,
and passed independent section-5 Gemini reviews** (uncommitted, awaiting the user's own commits). R0:
the `crawler/` package, `crawler/mock_api.py` (injectable endpoint stub), `tests/`, `pyproject.toml`
(httpx pinned; `dev`/`llm` extras), and deliverables. R1: `crawler/urls.py` (`normalize` +
`same_domain`, stdlib-only, DRY single dedup-key producer) greened by 20 tests in
`tests/test_urls.py`, built test-first with a test-author subagent then a separate implementer
subagent per CLAUDE.md section 3. Gemini auth is fixed (API-key via gitignored `.env`; reviews via
`gemini --skip-trust` from Bash). Both reviews returned no critical/warning issues that required code
changes (R1's one warning was a documented in-scope simplification).

## Done
- [x] Requirements / findings / best-practices / planning prompt / CLAUDE.md (§7) — uncommitted
- [x] Phase 1 roadmap `plans/PLAN_ROADMAP.md` (approved) — uncommitted
- [x] RP — PRD `plans/PRD.md` (consolidated spec, incl. filename + eval-oracle updates) — uncommitted
- [x] Deep dives R1-R5 (`PLAN_R1_urls` ... `PLAN_R5_manifest_cli`) — uncommitted
- [x] R0+R1 execution plan approved (`~/.claude/plans/ok-we-are-ready-quiet-parrot.md`) — uncommitted
- [x] R0 scaffolding + `mock_api.py` implemented, smoke-green on 3.13, Gemini review clean — uncommitted (user commits)
- [x] R1 `urls.py` (`normalize` + `same_domain`) test-first, 20 tests green, Gemini review clean — uncommitted (user commits)

## In progress
- [ ] R0 and R1 waiting on the **user's commits** (they commit themselves; commands provided).

## Next step
- User commits R0, then R1 (two separate logical commits). Then start **R2** (fetcher / retry
  state machine) per the roadmap: needs `pytest-asyncio` installed and `mock_api.py` extended
  with the scripted-failure surface it already exposes.
- Full `pip install -e .[dev]` still deferred until R2 (which needs httpx + pytest-asyncio).
- Still-unwritten lightweight sub-plans (later): **R6** and the **§9b eval harness**.

## Open questions / decisions pending
- ~~Section-5 review gate blocked (Gemini auth)~~ — **RESOLVED**: API-key auth via gitignored `.env`;
  reviews run through `gemini --skip-trust` from Bash.
- Transcript export mechanism for Claude Code sessions not yet chosen (decide before R6).
- ~~Async HTTP client choice~~ — **RESOLVED: `httpx`** (2026-07-22).
- ~~Empty-path canonical form~~ — **RESOLVED**: `normalize("http://x.com")` -> `http://x.com` (empty path
  preserved, no forced `/`); R3 filename layer maps empty path -> `index`. Locked by an explicit R1 test.
- Manifest: serialize `links` per HTML record or just `link_count`? — decide in R5 review.
