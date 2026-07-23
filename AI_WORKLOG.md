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

## 2026-07-22 - R2 (retry/back-pressure state machine, test-first)

- Test-first per CLAUDE.md section 2: `crawler/state.py` (the pause/attempt state carried
  across a crawl) and `crawler/fetcher.py`'s `fetch_with_retry` (the status-code decision
  table - permanent-fail on 404/403, retry-with-backoff on 500, global-pause-and-retry on
  429, honoring `Retry-After` when present) were built against tests capturing each status
  code's behavior, including a capped `max_backpressure_attempts` so a stuck 429 loop can't
  retry forever.
- R2 section-5 review (Gemini gemini-2.5-pro) over `crawler/fetcher.py` + `crawler/state.py`:
  2 Warnings, 1 Nit, `state.py` clean. Warnings: (1) a 200 response with a `None`/absent
  `body` would raise an uncaught `TypeError` inside `base64.b64decode` and crash the worker -
  guarded so a null/empty body decodes to empty bytes instead (upholds the "one bad page
  never crashes the run" resilience requirement); (2) the 429 fallback backoff was
  incorrectly computed from the *local* 500-retry attempt counter, coupling an unrelated
  per-URL retry budget to the *global* back-pressure signal - decoupled via a fixed
  back-pressure attempt constant, with `Retry-After` still taking precedence when the API
  supplies it. Nit: `_wait_seconds` didn't guard against a negative `Retry-After` value -
  clamped to `[0, cap]` before jitter. All three fixed; 18 fetcher tests + full suite (38)
  green. Saved under `.gemini/reviews/review-2026-07-22-R2.md`.
- An e2e black-box harness + fixture site were added alongside R2 (`eef0ba6`) so later phases
  (R3 onward) have a standing regression check against real crawl behavior, not just unit
  tests.

## 2026-07-22 - R2b (`client.py` live-endpoint adapter, test-first)

- Test-first: `crawler/client.py`'s `fetch_url` - the gateway-mode adapter that calls the
  black-box `GET /fetch?url=` endpoint over `httpx` and decodes its base64-encoded `body`
  into bytes, matching the wire-format assumption documented in the README - plus 11 tests
  covering the happy path, non-200s, and malformed responses.
- R2b section-5 review (Gemini gemini-2.5-pro) over `crawler/client.py` +
  `tests/test_client.py`: one Nit only - the `_client` helper's docstring implied the
  `async with` context manager lived inside the helper itself, when it's actually opened by
  the caller (`fetch_url`); the helper only *returns* the right context manager (the injected
  session wrapped in `nullcontext`, or a fresh short-lived `httpx.AsyncClient`). Reviewed and
  accepted as accurate; the docstring wording fix was folded into a later pass rather than
  a standalone commit. No other findings - code and tests both called "exceptionally clean"
  and "robustly tested." Saved under `.gemini/reviews/review-2026-07-22-R2b.md`.
- Note (surfaced again during R4, see below): `fetch_url` returns already-decoded bytes,
  which turned out to be incompatible with how `fetch_with_retry` expects to receive and
  decode a response body itself. This mismatch went unnoticed at R2b review time since
  `fetch_url` wasn't yet wired into an end-to-end call path - it only became visible once R4
  needed a real adapter and had to add a second one (`fetch_direct`) instead of reusing this
  one. Flagged as a known, non-blocking gap (the R6 kickoff's loose end "Gemini pass-1 Nit"
  is the same underlying function).

## 2026-07-22 - R3 (content classification, processors, LLM fallback, test-first)

_No `.gemini/reviews/` artifact exists for R3 - unlike every other phase, this session's
review either wasn't run or wasn't saved. Rather than fabricate one, this entry documents
what was built and sourced from the commits themselves (`9670f81`, `aedc83a`); treat the
absence of an R3 review as a known process gap, not an oversight to paper over._

- **R3a** (`9670f81`) - the pure classification layer: `crawler/content.py` (`classify`,
  deciding html/image/video/pdf/other from response headers, URL extension, and - added
  later, see R4's prereq-fix note - a body-sniff override for lying `Content-Type` headers)
  and `crawler/models.py` (the shared `ManifestRecord`/`OtherDescriptor` dataclasses every
  later phase builds records against), test-first (`tests/test_content.py`).
- **R3b** (`aedc83a`) - turning a successful fetch into a saved, metadata-tagged record:
  `crawler/processors.py` (`process` and `build_filename` - the per-type metadata extraction
  required by the assignment: HTML title + link count, image dimensions + size, video
  duration + size, PDF page count + title) and `crawler/llm_fallback.py` (the optional
  batched `google-genai` classifier that rescues ambiguous `other`-bucket content), test-first
  (`tests/test_processors.py`, `tests/test_filenames.py`, `tests/test_llm_fallback.py`, plus
  binary fixtures: a one-page PDF, a 1x1 PNG, a small HTML page).
- Full detail on both isn't independently re-verifiable beyond the commits and their tests at
  this point - no review transcript survives to summarize findings from, if any were raised.

## 2026-07-22 - R4 (crawler orchestration, SQLite store, CLI)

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
  4 red on `No module named crawler.cli`). Committed as the 5-way split proposed in
  `PROGRESS.md` (`25d379e`, `d53c365`, `8df6a51`, `b791741`, `f287480`).

## 2026-07-23 - `_html_meta` asset-URL discovery fix (`f954f9d`)

- Bug found via live testing, not the harness: running the crawler against real sites
  (ynet.co.il, telechofesh.co.il) showed zero images or videos ever saved despite the pages
  genuinely containing `<img src>`/`<video src>` tags. Root cause: `processors._html_meta`
  only ever extracted `<a href>` anchor links, so asset URLs referenced via `<img src>`,
  `<video src>`, or `<source src>` (nested inside `<video>`/`<picture>`) were never surfaced
  as discoverable links, meaning the crawler could not enqueue them at all.
- Fixed test-first: `_html_meta` now also walks `img`/`video`/`source` tags for a `src`
  attribute, de-duplicating against the existing anchor hrefs so `link_count` still reflects
  distinct resources. Five new tests cover img/video/nested-source extraction, the anchor
  regression case, and graceful handling of assets with no/empty `src`.
- Same commit also reverted `--max-depth`'s default from 10 back to **3** and updated
  `tests/test_cli.py` to match, without a corresponding worklog note at the time - flagged
  here rather than left silent. The current default (verified against `crawler/cli.py`) is 3.
- **Process gap, self-flagged**: this commit skipped the normal CLAUDE.md section 5 gate - no
  Gemini review was run before it landed, unlike every other phase. It is already committed,
  its own tests pass, and the fix is narrowly scoped and low-risk, so R6 backfills this
  worklog entry to keep the history honest rather than re-litigating the commit or running a
  review after the fact.

## 2026-07-23 - R6 (deliverables finalization)

- Kickoff plan built via two parallel Explore subagents (repo/worklog/README state; the
  `--llm-fallback` `.env` bug) before writing anything; six loose ends from the kickoff prompt
  were genuinely the user's call and asked via `AskUserQuestion` rather than assumed: whether to
  backfill the R2/R2b/R3 worklog gap (yes), how to handle `ai-transcripts/` given Claude Code has
  no built-in export (convert local session JSONL to markdown + the user adds the earlier
  Claude-web transcript manually), whether to fix the deferred `fetch_url` asyncio.to_thread nit
  now that it's confirmed unused in the live CLI path (left deferred, documented), whether
  `--llm-fallback` needs an end-to-end smoke test (skipped per YAGNI - unit coverage already
  exercises the risky edges), how to fix the `.env` bug (in code, not just documented), and how to
  handle `f954f9d`'s process gap (worklog entry now, no retroactive review).
- **`.env` bug root-caused and fixed**: the user hit `--llm-fallback` warning "no
  GEMINI_API_KEY/GOOGLE_API_KEY found" despite a populated `.env` file. Root cause: nothing in the
  codebase ever loaded `.env` into `os.environ` - no `python-dotenv` dependency, no
  `load_dotenv()` call anywhere (confirmed via a repo-wide grep). Fixed test-first (a separate
  test-author subagent wrote a red test asserting `.env`-sourced keys reach `_build_llm_client`;
  a separate implementer subagent added `python-dotenv` to `pyproject.toml` and a
  `load_dotenv(find_dotenv(usecwd=True))` call in `cli.py`'s `main()`, choosing `usecwd=True`
  after discovering plain `load_dotenv()` walks up from the *module's* location and picked up an
  unrelated real `.env` during a test using a different working directory). Gemini review (direct
  CLI invocation, `GEMINI_CLI_TRUST_WORKSPACE=true` - the gemini-bridge MCP tool still can't
  resolve the CLI on this machine): no findings across correctness, secret-leakage,
  dependency-placement, and blocking-IO checks. Saved under
  `.gemini/reviews/review-2026-07-23-R6-dotenv-fix.md`.
- **AI_WORKLOG backfilled**: added the R2, R2b, and R3 entries that were missing (see above),
  sourced from `.gemini/reviews/review-2026-07-22-R2.md`/`-R2b.md` and git log for R2/R2b; R3 has
  no surviving review artifact, noted explicitly rather than invented. Added the `f954f9d` entry
  (see above) for the same reason.
- **`ai-transcripts/` populated**: wrote `tools/export_transcripts.py`, a one-off (not part of the
  `crawler` package, not graded logic) converter from Claude Code's local session JSONL logs to
  readable markdown, one file per session, 18 sessions total. **Found and redacted a real leaked
  secret** during the pre-commit review pass this same CLAUDE.md instructs ("if you see anything
  suspicious that might reveal secrets, double-check before pushing"): one session transcript
  contained a live-looking Gemini API key the user had pasted directly into a PowerShell command
  eight times over as it kept re-echoing in error output. The same session had already caught the
  leak in real time and told the user to regenerate the key immediately after, so it was likely
  already stale by the time of export - but the raw string still had no business sitting in a
  committed file regardless. Redacted the 8 occurrences and hardened the export script itself
  with a defensive regex-based redaction pass (Google/OpenAI-style key shapes) so re-running it
  can't reintroduce a similar leak. Re-scanned all 18 output files afterward - clean. A
  `ai-transcripts/README.md` placeholder explains the missing piece: the project's earliest
  planning happened in a Claude.ai (web) conversation, which has no session-export API, so the
  user will add that transcript manually.
- **README finalized**: filled all three `_TODO_` sections (Approach - the four-layer
  architecture; Running - the real `argparse` flag table sourced from `cli.py`, not guessed;
  Testing - verified `pip install -e .[dev]` + `python -m pytest` actually passes, 134/134) and
  updated "what I'd add with more time" to include the two consciously-deferred items from this
  session (the `fetch_url` nit, the missing `--llm-fallback` e2e test) and to drop nothing that
  turned out to already exist.
- **New deliverable**: `docs/PROJECT_OVERVIEW.html`, a self-contained architecture walkthrough
  plus an interview Q&A section, requested directly by the user (not in the original assignment
  scope) to prepare for their code-review interview on this project. Pure documentation, no
  Gemini-review gate per CLAUDE.md's scope (the gate is for graded logic).
- `PROGRESS.md` reconciled: its header had been stale since the R4 session (claiming R4 was still
  uncommitted; `git log` showed it landed, plus one further commit - `f954f9d` - that neither
  `PROGRESS.md` nor `AI_WORKLOG.md` had mentioned at all until this session).

## 2026-07-23 - R6 post-audit fixes (Claude Code, Sonnet 5)

- User requested a strict submission-readiness review: "is it ready for submission, does it
  fulfill the assignment, and is it over-engineered." Three read-only audit subagents (general-
  purpose type, dispatched in parallel) covered this independently: (1) requirements compliance
  against `plans/junior-mid_assignment.md`, item by item; (2) a strict CLAUDE.md-standards review
  (async guardrails, SOLID/DRY/YAGNI, error handling); (3) a simplification/over-engineering audit
  (reuse, simplification, efficiency, altitude). All three converged independently on the same
  handful of concrete findings, which is why they were trusted rather than re-verified from
  scratch.
- **Findings and the user's explicit decisions** (via `AskUserQuestion`, not assumed):
  - `llm_fallback.py` flagged by two agents as the single biggest over-engineering candidate (not
    even mentioned as nice-to-have in `REQUIREMENTS.md`). **User chose to keep it**, so it was
    left as-is and the README's Approach section gained a paragraph explicitly framing it as a
    deliberate optional extra beyond the assignment's graded scope, not accidental scope creep.
  - Three small issues were fixed together, test-first where the change touched graded logic:
    (a) `--max-depth`'s default disagreed across `cli.py` (`5`), `crawler.run()` (`3`), and the
    README (`3`) - `cli.py` changed to `3` to match the other two (the user asked for this
    directly, mid-turn, before the broader fix batch even started); (b) `client.py`'s `fetch_url`
    JSON-gateway adapter was dead code (confirmed via grep: never called outside its own 11-test
    file; `fetch_direct` is what `cli.py` actually uses, and duplicated `fetch_direct`'s
    transport-error-translation block) - deleted along with `tests/test_client.py` in full;
    (c) a resilience gap in `crawler.py`'s worker: an exception raised inside `process()` for any
    reason other than its own save-`OSError` path (e.g. a `classify()` bug) was silently absorbed
    by the worker's outer `except Exception`, so the URL vanished from the manifest with no
    record at all - a genuine violation of "every fetched URL yields a row." Fixed test-first (new
    red test `test_process_exception_yields_failed_record_not_a_silent_drop` in
    `tests/test_crawler.py`, confirmed failing before the fix), by wrapping the `process()` call
    in its own try/except that produces a `status="failed"` `ManifestRecord`. This required
    generalizing `_failed_record(url, result)` to `_failed_record(url, reason, http_status=None)`
    since a process()-stage exception has no fetch `result` object to read `.reason`/`.status`
    from; both call sites (fetch failure, process exception) were updated to the new signature.
  - `_mvhd_duration` (a hand-rolled MP4 `mvhd`-box byte parser in `processors.py`, existing only
    to make synthetic test-fixture videos report a duration despite `pymediainfo` being unable to
    read them) was flagged by the strict reviewer as the "strongest over-engineering candidate":
    complexity added to agree with a test fixture, not with real video files. **First proposed as
    a straightforward removal**, but before touching it a check of `tests/test_eval.py` (the
    graded e2e harness) surfaced a real blocker: Axis 4 asserts crawler duration matches the
    *oracle's* (`tests/fixtures/oracle_generator.py`) ground truth within 1.0s, and the oracle
    independently has the identical mvhd fallback, so removing the crawler's copy would make it
    disagree with its own grading harness on the synthetic fixture (duration `None` vs oracle's
    `5.0`). Surfaced this conflict back to the user rather than proceeding blindly (per
    `superpowers:receiving-code-review`'s "push back with technical reasoning" - the original
    review's "just remove it" recommendation didn't account for the harness dependency). **User
    chose to remove it anyway and relax the test.** Removed `_mvhd_duration` and simplified
    `_video_meta` to rely on `pymediainfo` alone (honest `duration=None` on unreadable stubs);
    relaxed `tests/test_eval.py`'s Axis 4 video branch to only assert accuracy when *both* the
    crawler and the oracle report a duration, rather than requiring the crawler to match a
    synthetic-fixture-specific parsing quirk. Updated `tests/test_processors.py`'s mvhd tests to
    match the new behavior (rename + assert `None` instead of `5.0`).
- **Gemini review attempted, could not run**: `mcp__gemini-bridge__consult_gemini_with_files`
  returned "Error: Gemini CLI not found" (unlike the earlier `.env`-fix session, where a direct
  CLI invocation worked around the MCP tool's resolution issue - this time `gemini-cli` itself
  isn't installed in the environment at all). Asked the user how to proceed rather than silently
  skipping the CLAUDE.md-mandated review gate; **user chose to skip external review for this
  diff** given its small, low-risk scope (dead-code removal, a resilience fix, a test
  simplification), accepting the gap explicitly rather than having it happen unnoticed.
- Full suite after all changes: **124 passed, 0 failed** (134 prior − 11 tests deleted with
  `test_client.py` + 1 new test for the `process()`-exception fix).
- README updated to match: the `mvhd`-fallback description in the Approach section removed, the
  new `llm_fallback.py`-is-optional-scope paragraph added, the stale `fetch_url` "what I'd add"
  note removed and replaced with a short note that it was deleted (not just deferred).
