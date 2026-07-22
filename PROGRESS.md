# PROGRESS — Web Crawler

_Last updated: 2026-07-22 · Current phase: R0 reviewed clean — ready for user to commit_

## Current state (one paragraph)
Planning is done and the R0+R1 plan approved. **R0 is implemented, smoke-green on Python 3.13, and
passed the section-5 Gemini review clean** (uncommitted, awaiting the user's own commit): the
`crawler/` package, `crawler/mock_api.py` (minimal injectable endpoint stub — base64 envelope +
scripted per-URL failures), `tests/`, `pyproject.toml` (httpx pinned; `dev`/`llm` extras), and
deliverable files (`README.md`, `AI_WORKLOG.md`, `ai-transcripts/.gitkeep`, `.gemini/PROJECT_CONTEXT.md`,
`.gitignore`). **Gemini auth is now fixed:** the deprecated free-tier OAuth was swapped for API-key
auth (`selectedType = gemini-api-key`) with the key in a gitignored `.env`, so both Gemini authoring
and the section-5 review work via the CLI (`gemini --skip-trust`, driven from Bash). The R0 review
found no critical/warning issues.

## Done
- [x] Requirements / findings / best-practices / planning prompt / CLAUDE.md (§7) — uncommitted
- [x] Phase 1 roadmap `plans/PLAN_ROADMAP.md` (approved) — uncommitted
- [x] RP — PRD `plans/PRD.md` (consolidated spec, incl. filename + eval-oracle updates) — uncommitted
- [x] Deep dives R1-R5 (`PLAN_R1_urls` ... `PLAN_R5_manifest_cli`) — uncommitted
- [x] R0+R1 execution plan approved (`~/.claude/plans/ok-we-are-ready-quiet-parrot.md`) — uncommitted
- [x] R0 scaffolding + `mock_api.py` implemented, smoke-green on 3.13, Gemini review clean — uncommitted (user commits)

## In progress
- [ ] R0 waiting on the **user's commit** (they commit themselves; commands provided). Then start R1.

## Next step
- User commits R0. Then start R1: author `tests/test_urls.py` + red stub `crawler/urls.py` ->
  confirm red -> implementer greens -> Gemini section-5 review -> user commits.
- Full `pip install -e .[dev]` deferred (heavy runtime deps unused until R2/R3; R1 needs only pytest).
- Still-unwritten lightweight sub-plans (later): **R6** and the **§9b eval harness**.

## Open questions / decisions pending
- ~~Section-5 review gate blocked (Gemini auth)~~ — **RESOLVED**: API-key auth via gitignored `.env`;
  reviews run through `gemini --skip-trust` from Bash.
- Transcript export mechanism for Claude Code sessions not yet chosen (decide before R6).
- ~~Async HTTP client choice~~ — **RESOLVED: `httpx`** (2026-07-22).
- ~~Empty-path canonical form~~ — **RESOLVED**: `normalize("http://x.com")` -> `http://x.com` (empty path
  preserved, no forced `/`); R3 filename layer maps empty path -> `index`. Locked by an explicit R1 test.
- Manifest: serialize `links` per HTML record or just `link_count`? — decide in R5 review.
