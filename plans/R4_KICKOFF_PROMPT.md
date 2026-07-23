ROLE: You are a software architect producing a REVIEW-READY EXECUTION PLAN for Phase R4 of this
web crawler. 

WORKFLOW GATE: Operate on ReAct (Reason -> Act -> Observe -> repeat). Before proposing the plan,
READ these files and confirm you have them: plans/PRD.md (sections 3, 5, 7, 8, 10, 11 — the
concurrency/termination model, dedup rules, SQLite persistence, and acceptance criteria),
plans/PLAN_R4_*.md if present (the authoritative R4 deep-dive; if absent, derive scope from PRD
section 7 and the roadmap and SAY SO), CLAUDE.md (engineering principles + TDD + subagent separation
+ review gate), and the current committed/uncommitted core so your plan matches real interfaces:
crawler/fetcher.py (fetch_with_retry + FetchResult), crawler/state.py (State: pause_until,
used_slugs, pending_other, advance_pause), crawler/urls.py (normalize + same_domain),
crawler/content.py (classify), crawler/processors.py (async process + build_filename + FOLDER_MAP),
crawler/llm_fallback.py (classify_other_batch + relabel_and_reextract + LLM_BATCH_SIZE),
crawler/models.py (ManifestRecord + OtherDescriptor), crawler/client.py (fetch_url),
crawler/mock_api.py, and the e2e harness tests/test_eval.py (+ test_oracle_generator.py,
test_server_fixture.py) — R4 is what makes that harness pass.

WHAT WAS JUST DONE (R0-R3, the ground you build on):
- R0 crawler/mock_api.py: injectable black-box endpoint (statusCode/headers/base64 body), same wire
  shape as the live client.
- R1 crawler/urls.py: normalize(url, base=None) is the ONE dedup key; same_domain(url, seed) is
  exact-host match. Pure, no IO.
- R2 crawler/fetcher.py + state.py: fetch_with_retry(url, fetch, state, ...) -> FetchResult, the ONE
  status->decision retry/back-pressure state machine (404/403 permanent; 429 global pause via
  state.pause_until with a cap; 500 budgeted retries). HTTP outcomes are values, never exceptions.
- R2b crawler/client.py: fetch_url — the live-endpoint adapter (duck-typed like mock_api.fetch).
- R3 (just finished, test-first + Gemini-reviewed, 28 tests green):
  * crawler/content.py: classify(body, headers, url) -> (type, ext), header -> ext -> magic-sniff
    -> other, pure, never raises.
  * crawler/processors.py: async process(result, out_dir, state, *, max_content_bytes=50MB) ->
    ManifestRecord. Routes, saves bytes (asyncio.to_thread), extracts one metadata field-set per
    type (degrade-to-null), returns a record. HTML puts RAW hrefs on record.links (NOT normalized or
    domain-filtered — that is deliberately R4's job). `other` assets append an OtherDescriptor to
    state.pending_other. FOLDER_MAP and the per-type extractors are the single source of truth here.
  * crawler/llm_fallback.py: classify_other_batch(descriptors, client, *, few_shot) -> {url: label}
    (ONE injected google-genai call per batch; returns {} on None/empty/error; feature-flagged,
    never logs the key) and relabel_and_reextract(labels, records, out_dir, state) (move other/ ->
    <type>/, re-extract locally, idempotent, never raises). LLM_BATCH_SIZE = 20.
  * crawler/state.py extended with used_slugs (slug registry) and pending_other (descriptor list).
  * crawler/models.py: ManifestRecord (mutable; to_dict omits raw links) + OtherDescriptor (frozen).

THE R3<->R4 SEAMS R3 LEFT EXPLICIT FOR YOU (honor them; do not re-implement R3 logic):
- Dedup + domain + depth are R4's. process returns record.links as raw hrefs; R4 must, for each
  href: normalize(href, base=record.url) -> same_domain(normalized, seed)? -> unvisited? -> within
  max_depth? -> add-to-visited AND enqueue TOGETHER, synchronously (no await between the visited
  check and the visited add — this is the graded dedup race, PRD section 5/11).
- Concurrency + termination are R4's: one asyncio.Queue frontier of (url, depth); ~5 workers;
  match every queue.get() with task_done(); terminate on queue.join(). Global 429 back-pressure:
  every worker honors state.pause_until before fetching (R2 sets it; R4 respects it).
- Only result.ok is saved. A 404/403/500/error FetchResult is NEVER passed to process (a failure is
  never a saved page — aligns with the harness oracle and the current 4 pre-existing test_eval
  failures). R4 records failures as status="failed"(+reason) in the store, not as content.
- The LLM batch flush TRIGGER is R4's: flush state.pending_other when it reaches LLM_BATCH_SIZE
  during the run and once more at end-of-run (drain), then run the single-threaded
  relabel_and_reextract pass over the returned labels. R3 owns the classifier/relabel LOGIC; R4 owns
  WHEN. Keep the relabel pass single-threaded (not from many workers) to avoid concurrent file moves.

SCOPE — FULL R4 (per PRD sections 3 and 7):
1. crawler/crawler.py — the orchestration: build the frontier, seed it, spawn the bounded worker
   pool, drive one URL's journey (dequeue -> honor pause_until -> fetch_with_retry -> on ok: process
   -> collect record -> if HTML enqueue discovered links per the dedup/domain/depth rules -> on
   failure: record failed -> task_done), terminate on drain, then run the end-of-run LLM flush +
   relabel pass. Expose an async run(...) entry point.
2. crawler/store.py — SQLite write-through persistence (stdlib sqlite3, a local crawler.db):
   visited/pending/failed(+reason)/metadata rows. EVERY store call via asyncio.to_thread; a DB write
   failure is logged and swallowed (never crashes a URL). The in-memory visited set in state stays
   the SYNCHRONOUS dedup gate — the DB is an audit layer, NEVER routed through the check-and-add.
3. crawler/cli.py (+ crawler/__main__.py) — parse seed, max_depth, workers, out_dir, and the
   --llm-fallback feature flag (+ API-key wiring, off by default); construct the concrete fetch
   (client.py for real, mock for tests) and call crawler.run(). This is what `python -m crawler.cli`
   in tests/test_eval.py invokes — building it turns the 4 pending test_eval failures green.
   (Decide whether the visited set lives on State or in crawler.py, and whether manifest writing is
   R4 or deferred to R5 — PRD says manifest.json is written once at end and DERIVES from the store;
   propose the split and justify it.)

HARD CONSTRAINTS the plan must enforce (call each out explicitly):
- No await between the visited check and the visited add (synchronous check-and-add at enqueue).
- No blocking IO in a coroutine: aiohttp/httpx, asyncio.sleep, asyncio.to_thread only; every sqlite3
  call and every processors/llm_fallback call already offloads — keep it that way.
- One normalize() is the only dedup key; one status->decision map (already in fetcher) is the only
  retry policy; one FOLDER_MAP. Do not duplicate any of them.
- Every queue.get() matched by task_done(); terminate via queue.join(); no worker can hang the join.
- 429 is global (state.pause_until slows ALL workers); bounded concurrency (~5). Only result.ok is
  saved; failures are persisted as failed(+reason), never as content.
- logging module throughout (getLogger(__name__)), normalized URL as correlation key, no secrets.
- Readability > SOLID/DRY > cleverness. YAGNI: no Redis, no second queue, no resumability, no token
  bucket, no robots.txt, no 3xx following — README future-work only.

WORKFLOW the plan must lay out (per CLAUDE.md section 5 order of operations):
- Tests-first with SEPARATE subagents: a test-author subagent writes tests/test_crawler.py (frontier
  + dedup + domain + depth + termination + failure-is-not-saved + 429-pause-honored, driven against
  mock_api) and tests/test_store.py (write-through rows, to_thread, DB failure swallowed) from PRD
  sections 5/7/8 — it does NOT see/write the implementation. A separate implementer subagent greens
  them without editing the tests. Both on ReAct. Confirm the existing e2e tests/test_eval.py goes
  from RED (No module named crawler.cli) to GREEN once cli.py + crawler.py + store.py land.
- Then Gemini review via the gemini CLI (the gemini-bridge MCP could not resolve the CLI last phase;
  invoke gemini directly with GEMINI_CLI_TRUST_WORKSPACE=true and PATH including
  %APPDATA%\npm, using @file references) on crawler.py + store.py + cli.py + the new tests. Focus:
  the synchronous visited check-and-add (no await between), task_done/join correctness, 429 pause
  honored by all workers, failures-not-saved, store to_thread + swallowed-failure, LLM flush trigger
  + single-threaded relabel, logging/no-secrets. Address findings.
- Ask my permission before any commit. Commits split by concern (e.g. "R4a crawler orchestration +
  dedup/termination", "R4b SQLite write-through store", "R4c CLI + entrypoint + feature flag").
  Update PROGRESS.md at each step.

DELIVERABLE (the plan document): produce, for MY review before coding:
1. A precise test list per test file (each case = intent + inputs + expected), derived from PRD
   sections 5/7/8 and the acceptance criteria (A1-A17), plus the confirmation that test_eval flips to
   green.
2. Final public interfaces/signatures for crawler.py (run + worker), store.py (open/upsert/mark/read
   helpers), and cli.py (arg names + defaults), matching the committed fetch_with_retry / process /
   classify_other_batch / relabel_and_reextract / State / normalize / same_domain shapes.
3. Build order and the subagent delegation breakdown (who does what, in what sequence).
4. Concrete decisions with defaults + rationale: worker count default (~5), max_depth default, where
   the visited set lives (State vs crawler-local), the SQLite schema (tables/columns/indices), whether
   R4 writes manifest.json or defers it to R5, how the end-of-run LLM flush + relabel is sequenced,
   and the CLI arg surface incl. --llm-fallback wiring.
5. Open questions / risks that need MY decision before implementation starts — including the known
   test_eval oracle question (does the oracle expect error endpoints to be "discovered but not
   saved", and does the assertion need reconciling, or is R4's failures-not-saved behavior the
   correct side of it?).

DO NOT: write implementation code, modify committed files, run pytest as if implementing, or commit
anything. Plan only, then stop and present it for review.
