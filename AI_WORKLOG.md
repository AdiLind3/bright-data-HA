# AI Worklog

A living record of how AI tooling was used to build this crawler: Claude Code as the
primary implementer/orchestrator, and Gemini (intended) as the independent test-author
and code reviewer. Transcripts live under `ai-transcripts/`.

## 2026-07-22 - Planning and R0 scaffolding

- Two-phase planning completed: `plans/PLAN_ROADMAP.md` (the ordered workstreams) and
  `plans/PRD.md` plus the per-section deep dives `plans/PLAN_R1..R5`.
- Delegation model agreed: Gemini authors the tests, a separate Claude implementer
  greens them, Gemini then reviews the implementation it did not write (independence
  per `CLAUDE.md` sections 3 and 5).
- R0 scaffolding: delegation to the Gemini CLI initially failed - the CLI 0.51.0
  free-tier OAuth ("Gemini Code Assist for individuals") is deprecated. Fixed by
  switching the CLI to API-key auth (`security.auth.selectedType = gemini-api-key`)
  with the key supplied via a gitignored `.env`. Claude implemented the R0 scaffolding
  directly (Gemini authoring is reserved for the R1 tests): the `crawler/` package,
  `crawler/mock_api.py` (minimal injectable endpoint stub), `tests/`, `pyproject.toml`,
  and the deliverable files.
- R0 section-5 review: ran the independent Gemini review (gemini-2.5-pro) over
  `mock_api.py` + `pyproject.toml` against the CLAUDE.md checklist. Result: no critical
  or warning findings; one suggestion (functional-vs-mutating scripted queue) reviewed
  and deliberately not actioned - the in-place consumption is the intended stateful
  behavior that lets a URL return different codes across retry attempts. Saved under
  `.gemini/reviews/` (gitignored).

## 2026-07-22 - R1 (pure URL core, test-first)

- Separation of duties per CLAUDE.md section 3: a **test-author** Claude subagent wrote
  `tests/test_urls.py` (20 test instances from PRD section 5 / PLAN_R1) plus a red
  `NotImplementedError` stub `crawler/urls.py`; confirmed red for the right reason. A
  **separate implementer** Claude subagent then wrote `crawler/urls.py` to green all 20
  without editing the tests. Empty-path decision pinned by test: `normalize("http://x.com")`
  stays `http://x.com` (no forced slash).
- R1 section-5 review (Gemini gemini-2.5-pro): no critical findings. One warning
  (`netloc.lower()` also lowercases userinfo) reviewed and kept - it is correct for every
  in-scope input (userinfo is out of scope per PLAN_R1 section 1) and more robust for IPv6
  than the suggested alternative; addressed by making the scope decision explicit in a code
  comment. Two suggestions (extra port/userinfo tests; inline the `_host` helper) declined
  with rationale (minimal-tests directive; readability of the named helper). Saved under
  `.gemini/reviews/` (gitignored).
