# PROGRESS — Web Crawler

_Last updated: 2026-07-22 · Current phase: Planning complete (R1-R5 deep-dived) — pre-implementation_

## Current state (one paragraph)
Two-phase planning is done. Phase 1 produced `plans/PLAN_ROADMAP.md` (approved: RP -> R0 -> R1 ->
... -> R6). Phase 2 produced `plans/PRD.md` (RP — the consolidated implementation spec) and the
five core per-section deep dives `plans/PLAN_R1_urls.md` ... `plans/PLAN_R5_manifest_cli.md`, each
reviewed and adjusted with the user. Two design changes were folded in during review: (1) readable
sanitized-URL-slug filenames instead of an opaque hash; (2) a fetch-once/classify-many layered
classifier (Content-Type -> extension -> magic-byte sniff -> `other`) with an optional, batched,
few-shot `google-genai` fallback that classifies the accumulated `other` pile in one call and
degrades gracefully. Per-unit Gemini review via the `gemini-bridge` `consult_gemini_with_files`
tool is baked into every section's delegation. No implementation code exists yet.

## Done
- [x] Requirements / findings / best-practices / planning prompt / CLAUDE.md (§7) — uncommitted
- [x] Phase 1 roadmap `plans/PLAN_ROADMAP.md` (approved) — uncommitted
- [x] RP — PRD `plans/PRD.md` (consolidated spec, incl. filename + eval-oracle updates) — uncommitted
- [x] Deep dives R1-R5 (`PLAN_R1_urls` ... `PLAN_R5_manifest_cli`) — uncommitted

## In progress
- [ ] Nothing actively in the tests-first -> implement -> review -> commit loop. Planning paused by user.

## Next step
- Remaining lightweight sub-plans NOT yet written: **R0** (scaffolding/`mock_api.py`/deliverables
  mechanics), **R6** (README/`AI_WORKLOG.md`/transcripts), and the **§9b eval harness** (fixture
  site + classic-scraper oracle). Then begin implementation in a fresh session, R0 first, using
  TDD + separate test-author/implementer subagents + per-unit Gemini review per each PLAN_R*.md.

## Open questions / decisions pending
- Transcript export mechanism for Claude Code sessions not yet chosen (decide in R0).
- Confirm final async HTTP client choice: `aiohttp` vs `httpx`.
- Empty-path canonical form (`http://x.com` -> `""` vs `"/"`) — pin in R1 tests; feeds R3 `index` filename.
- Manifest: serialize `links` per HTML record or just `link_count`? — decide in R5 review.
