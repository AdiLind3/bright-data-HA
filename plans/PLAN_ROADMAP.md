# PLAN_ROADMAP — Web Crawler Take-Home

_Phase 1 deliverable. Ordered workstreams for delivering the crawler, matching the phased plan
in `FINDINGS_AND_PLAN.md` §5. No implementation code lives here — this is the map._

Requirement tags: **M** = Must · **Mp** = Must-peripheral · **S** = senior baseline
(expected-but-unstated) · **N** = nice-to-have (README-only, not built).

---

## Roadmap — ordered workstreams

### RP — PRD (Product Requirements Document) — **do first**
- **Goal:** Produce `plans/PRD.md`, a single implementation-facing spec consolidating scope from
  `REQUIREMENTS.md` + `FINDINGS_AND_PLAN.md`: problem statement, in/out-of-scope (YAGNI line),
  the module contract (one responsibility per file per §3 architecture), the status→decision
  table, URL-normalization + dedup rules, filename/manifest schema, per-requirement acceptance
  criteria, and the test matrix. Authoritative "what we build and how we know it's done" — no
  new decisions, just consolidation.
- **Dependencies:** none.
- **Satisfies:** clean structure / sensible design (S); anchors every M/Mp requirement to an
  acceptance criterion so nothing graded is missed.
- **Effort:** S (writing; pure consolidation of settled decisions).

### R0 — Scaffolding, mock endpoint & deliverables mechanics
- **Goal:** Stand up repo layout, deps, a deterministic-with-injectable-failures `mock_api.py`,
  and start the living deliverables (`AI_WORKLOG.md`, `PROGRESS.md`, transcript export path).
- **Dependencies:** none.
- **Satisfies:** deliverables scaffolding (M); enables every later phase; mock (decision #2).
- **Effort:** M (mostly wiring; deliverables mechanics are cheap-but-easy-to-forget points).

### R1 — Pure URL core (`urls.py`) — test-first
- **Goal:** One `normalize()` (the sole dedup key) and one `same_domain()` (exact host match).
- **Dependencies:** RP, R0.
- **Satisfies:** never-visit-twice + dedup (M-core), stay-on-domain (M-core).
- **Effort:** S (small, pure, high test value — the graded core).

### R2 — Fetcher / retry state machine (`fetcher.py`) — test-first
- **Goal:** `fetch_with_retry()` implementing the one status→decision map: 200 return;
  404/403 permanent; 429 global back-pressure; 500 capped backoff+jitter.
- **Dependencies:** R0 (mock), R1 (normalize for logging keys), `state.py` (`pause_until`).
- **Satisfies:** retry/status logic (M-core, explicitly graded), don't-overwhelm-API (M-core),
  transient-failures-don't-crash (S/M).
- **Effort:** L (the graded heart; ~60% effort bucket lives here + R4).

### R2b — Live endpoint adapter (`client.py`) — test-first
- **Goal:** The concrete `fetch` for real runs: `GET /fetch?url=` → raw `{statusCode, headers,
  body}`, body base64-decoded to bytes. Satisfies R2's duck-typed `fetch`; mirrors `mock_api`'s
  wire shape. See `PLAN_R2b_client.md`.
- **Dependencies:** R0 (mock shares the wire shape), R2 (the callable it feeds).
- **Satisfies:** "write your crawler as if this endpoint is live" (M); documents the base64
  body-encoding assumption (S).
- **Effort:** S (small adapter; the value is the documented wire-format decision).

### R3 — Processors + content routing (`content.py`, `processors.py`)
- **Goal:** Classify by `Content-Type` → route to html/image/video/pdf; save file with
  collision-safe name; extract the one required metadata field per type, degrading to `null`.
- **Dependencies:** R2 (needs fetched body+headers).
- **Satisfies:** save four types into type-separated folders + collision-safe names (M-core),
  per-type processing → manifest fields (Mp), Content-Type-lies + graceful degradation (S).
- **Effort:** M (visible but deliberately least-effort; guard the blocking-parser `to_thread` trap).

### R4 — Orchestration (`crawler.py`, `state.py`)
- **Goal:** Single `asyncio.Queue` frontier, ~5 workers, synchronous visited check-and-add at
  enqueue time, global `pause_until`, `queue.join()`/`task_done()` termination.
- **Dependencies:** R1, R2, R3.
- **Satisfies:** crawl-by-following-links (M-core), bounded concurrency + global 429
  back-pressure (M-core), resilience/don't-crash (S/M).
- **Effort:** L (the other half of the ~60% core; asyncio traps concentrate here).

### Rdb — SQLite write-through persistence (`store.py`) — test-first
- **Goal:** stdlib `sqlite3` at `<out_dir>/crawler.db` recording visited/pending/failed(+reason)/
  metadata; all writes via `asyncio.to_thread`. The in-memory `visited` set stays the synchronous
  dedup gate — SQLite is write-through only. Manifest derives from it. See `PLAN_Rdb_store.md`.
- **Dependencies:** R4 (write-through call sites + `ManifestRecord`); wired in R5.
- **Satisfies:** the assignment's recommended database (Mp); persistent audit trail (S). No Docker,
  no server DB, no second queue (deliberate scope — README future work).
- **Effort:** S–M (small SQL surface; the care is the to_thread offload + keeping the gate in-memory).

### R5 — Manifest, logging & CLI (`manifest.py`, `cli.py`)
- **Goal:** Read records back from the `store` (Rdb) → write `manifest.json` once at end; progress
  logging via `logging`; parse seed / `max_depth` / workers / out_dir / `--db-path`; wire the
  concrete `fetch` (`client.py`/`mock_api`) + `Store` + optional llm client.
- **Dependencies:** R3 (records), R4 (run loop), R2b (`client` fetch), Rdb (`store`).
- **Satisfies:** manifest output (Mp), logging/progress (Mp), `max_depth` safety bound (N-cheap).
- **Effort:** S (glue; small).

### R6 — Deliverables finalization
- **Goal:** README (approach, assumptions, "what I'd add with more time" = scope-cuts as
  judgment); finalize `AI_WORKLOG.md`; commit transcripts to `ai-transcripts/`.
- **Dependencies:** R0–R5 substantially done.
- **Satisfies:** README + AI worklog + committed transcripts (M deliverables).
- **Effort:** S (writing, not code; started in R0, closed here).

---

## Dependency chain (linear with one fan-in)

```
RP → R0 → R1 → R2 → R2b → R3 → R4 → Rdb → R5 → R6
             \___________________/            (R4 fans in from R1+R2+R3)
                                    \____/     (Rdb after R4; R5 reads store + wires client)
```
R2b (`client.py`) sits alongside R2 (any time after R2's contract is fixed). Rdb (`store.py`) lands
after R4 (it needs the worker-loop write-through call sites) and before R5's manifest-from-DB.

## Per-section delegation (Phase 2)

Each implementable section (R1, R2, R2b, R3, R4, Rdb, R5) follows `CLAUDE.md`: **test-author** subagent writes failing
tests first → separate **implementer** subagent makes them pass without editing tests →
**Gemini code review** (below) → address findings → ask permission → commit → update
`PROGRESS.md`. Every subagent runs ReAct (Reason → Act → Observe).

### Gemini review loop (incremental — not just end-of-section)

- **Trigger — after each major change or each completed unit** (a finished function or class,
  not only a finished file/section), delegate the just-written files to Gemini before moving on.
- **Mechanism:** the `gemini-bridge` MCP tool **`consult_gemini_with_files`** — pass the touched
  file(s) plus a focused prompt (the unit's intent + the `CLAUDE.md` §5 checklist: correctness,
  readability, SOLID/DRY/YAGNI, error handling, and the asyncio traps — no `await` between
  visited check-and-add, blocking parsers via `asyncio.to_thread`, every `queue.get()` matched
  by `task_done()`).
- **Independence:** Gemini is a different model than the one that wrote the code — satisfies the
  §5 "independent eyes only" rule. `/gemini-review` remains the heavier full-session pass.
- **ReAct:** each Gemini finding is an Observe step — reason about validity, act (fix or flag
  back), observe, continue. Surface findings to the user; address before requesting commit.
- The §5 end-of-section review still runs as the final pass over the whole section's diff.
