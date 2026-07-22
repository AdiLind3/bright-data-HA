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

## 2026-07-22 - R4 (crawler orchestration, SQLite store, CLI) - gap: R2, R2b, R3 entries pending

_Note: this entry covers today's R4 session only. R2/R2b/R3 have review artifacts under
`.gemini/reviews/` (`review-2026-07-22-R2.md`, `-R2b.md`) but no worklog write-up yet -
flagged for a later backfill pass._

- Plan built via three parallel Explore subagents (core module interfaces, PRD/plan docs,
  test-harness contract) before any code was written; two decisions surfaced as genuinely
  the user's to make were asked via `AskUserQuestion` rather than assumed: (1) the Axis-1
  tension where the e2e oracle's `on_domain_urls` included error routes while the harness
  compares it against the crawler's saved-only set - resolved by fixing the oracle
  (saved-only), not the harness; (2) the SQLite schema shape - resolved as the two-table
  `urls`+`metadata` design (per `plans/PLAN_Rdb_store.md`) plus a `records` view so the
  harness's `SELECT * FROM records` is satisfied. A third question (the `max_depth` default)
  came from the user pushing back mid-review on the plan's proposed default of 3, which on
  reflection was too shallow for real coverage - raised to 10 (still bounded, overridable).
- Two pre-existing R3 gaps had to be fixed before the e2e harness could pass, each done
  test-first with a separate test-author/implementer subagent pair (CLAUDE.md section 3),
  not folded into the R4 implementer's work: `content.classify` needed an HTML-body-sniff
  override so a lying binary `Content-Type` (e.g. `image/jpeg` on an HTML body) still
  classifies `html` (the `header_lie.jpg` harness fixture); `processors._video_meta` needed
  an `mvhd`-box duration fallback matching the independent oracle's own fallback, since
  `pymediainfo` cannot read the synthetic stub `.mp4` fixture.
- R4 build, test-first throughout: `crawler/crawler.py` (bounded worker pool over one
  `asyncio.Queue`, the synchronous visited check-and-add with no `await` between check and
  add, global 429 pause), `crawler/store.py` (SQLite write-through, every call via
  `asyncio.to_thread`, swallowed on failure), `crawler/manifest.py` +
  `crawler/cli.py`/`__main__.py` (the `python -m crawler.cli` entry point), and a
  `fetch_direct` adapter added to `crawler/client.py` for the plain-HTTP fixture server
  (kept base64-body-shaped so `fetch_with_retry`'s own decode stays the only decode point -
  `client.fetch_url`, the existing gateway adapter, returns already-decoded bytes and is
  actually incompatible with `fetch_with_retry` as it stands; flagged as a latent R2b issue,
  out of R4 scope, not touched).
- Gemini review (CLI direct invocation, `GEMINI_CLI_TRUST_WORKSPACE=true`, since the
  gemini-bridge MCP tool could not resolve the CLI): two passes. Pass 1 found 2 Major (no
  shared `httpx.AsyncClient` across a crawl; the worker called `store.mark_saved` even when
  `process()` itself reported a failed status, causing DB/manifest drift) and 2 Minor (the
  429 wait didn't re-check after an extended pause; `store._read_records_sync` could leak
  `row_factory=sqlite3.Row` on a mid-query exception), plus 1 Nit (pre-existing `fetch_url`
  JSON decode not off-thread - left as a follow-up, out of scope). All 4 fixed test-first;
  pass 2 verified each fix correct with no new issues, verdict SHIP. Saved under
  `.gemini/reviews/review-2026-07-22-R4.md`.
- A fifth issue was caught by the user's own read of `cli.py` after the Gemini passes, not by
  Gemini: `_build_llm_client` constructed the `google-genai` client
  (`genai.Client(api_key=...)`) outside any `try/except`, so a raising constructor would
  crash the entire crawl (`main`'s outer handler returns 1) instead of degrading the LLM
  fallback to `None` as the function's own docstring promised (A15). Fixed test-first,
  mirroring the existing `ImportError` guard immediately above it.
- Full suite: 127 passed, 0 failed, including all 5 `tests/test_eval.py` e2e tests (previously
  4 red on `No module named crawler.cli`). Uncommitted at end of session, pending permission;
  proposed 5-way commit split recorded in `PROGRESS.md`.
