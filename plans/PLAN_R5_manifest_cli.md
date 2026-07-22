# PLAN R5 — Manifest, logging & CLI (`manifest.py`, `cli.py`)

_Phase 2 deep-dive for roadmap item **R5**. Depends on R4 (`crawl` returns
`list[ManifestRecord]`) and R3 (record shape in `models.py`). Small glue that turns a completed
run into the on-disk deliverables and gives the crawler a runnable entry point. Low effort — but
it is the seam the grader actually runs, so correctness of the wiring matters._

---

## 1. Scope

**Builds:**
- `crawler/manifest.py` — serialize the collected `list[ManifestRecord]` to `manifest.json`
  **once at the end** of the run (with a small run summary block).
- `crawler/cli.py` — parse CLI args, configure `logging`, construct the concrete injected
  dependencies (real `fetch` client / `mock_api`; optional `google-genai` client), call
  `crawl(...)`, then invoke the manifest writer. The `python -m crawler` entry point.

**Does NOT build (YAGNI line):**
- No orchestration/dedup/back-pressure (R4), no classification/extraction (R3), no retry (R2).
  R5 only *wires and serializes*.
- No config file / env-driven config framework — a handful of `argparse` flags (PRD §2).
- No incremental/streaming manifest, no per-record flush, no DB. One JSON write at the end
  (FINDINGS §3: "write manifest.json once at the end").
- No log-file rotation / structured-JSON logging stack — stdlib `logging` to stderr with a
  sensible format and a `--log-level` flag is enough.

---

## 2. Design

### 2.1 Manifest writing
- Input: the records **read back from the `store` (SQLite)** — the persistent source of truth
  (Rdb) — so the manifest and DB never disagree (DRY, PRD §6). `crawl` also returns the in-memory
  `list[ManifestRecord]`; use it as a fallback/convenience mirror, but the DB is authoritative.
  Output: `<out_dir>/manifest.json`, UTF-8, `ensure_ascii=False` (Hebrew/UTF-8 safe per global
  rule), `indent=2` for readability.
- **Shape** = a top-level object with a `summary` block + the `records` array (PRD §6 record):
  ```jsonc
  {
    "summary": { "seed": "...", "visited": 42, "saved": 40, "failed": 2,
                 "by_type": {"html": 10, "image": 20, "video": 3, "pdf": 5, "other": 2},
                 "other_relabeled": 1 },
    "records": [ { "url": "...", "normalized_url": "...", "type": "image", "path": "output/images/...",
                   "status": "saved", "content_type": "image/png", "size_bytes": 12345,
                   "metadata": { "width": 800, "height": 600, "size_bytes": 12345 } } ]
  }
  ```
  (`links` is internal to the crawl and need not be serialized — omit or keep a `link_count`;
  decide in review. Keeping the manifest lean is the goal.)
- **Writing is blocking IO** but happens **after** the event loop finishes (post-`crawl`), so a
  plain synchronous `json.dump` is fine here — no coroutine to block. Stated so it doesn't look
  like an inconsistency with the `to_thread` rule (that rule is about *inside* the loop).
- The writer is pure-ish: `write_manifest(records, out_dir) -> Path`; the summary is derived from
  the records (one function, DRY — no counting logic duplicated in `cli.py`).

### 2.2 CLI + wiring
- `argparse` flags (PRD §2 / FINDINGS scope):
  | flag | default | purpose |
  |------|---------|---------|
  | `seed` (positional) | — | seed URL, required |
  | `--out-dir` | `./output` | output root |
  | `--workers` | `5` | worker coroutines |
  | `--max-depth` | `3` | safety bound on crawl depth |
  | `--max-content-bytes` | `50_000_000` | size guard (R3) |
  | `--llm-fallback` | off | enable the `other`-batch LLM pass |
  | `--db-path` | `<out_dir>/crawler.db` | SQLite write-through store (Rdb) |
  | `--log-level` | `INFO` | logging verbosity |
- **Wiring / Dependency Inversion payoff:** `cli.py` is the *only* place concrete implementations
  are chosen — it constructs the real HTTP `fetch` (`client.fetch_url`, R2b) or points at `mock_api`
  for a local demo, opens the SQLite `Store` (R2b/Rdb) at `--db-path` and `await store.init()`, and,
  if `--llm-fallback`, the `google-genai` client (reading the API key from env; absent key → warn
  and disable, never crash). It then calls `crawl(seed, fetch, ..., llm_client=..., store=store)`
  and builds the manifest from the store. Everything below stays swappable and testable.
- Entry: `python -m crawler <seed> [flags]` via `crawler/__main__.py` → `cli.main()`.
  `asyncio.run(crawl(...))` is invoked here (the one `asyncio.run` in the app).

### 2.3 Logging configuration (CLAUDE.md mandate — R5 owns the *setup*)
- `cli.py` calls `logging.basicConfig(level=<--log-level>, format="%(asctime)s %(levelname)s
  %(name)s %(message)s")` **once**. Modules elsewhere only `getLogger(__name__)` (already planned
  in R2/R3/R4) — R5 configures, it does not sprinkle config across modules (single source).
- On completion, log the same summary that goes into the manifest (visited/saved/failed/by_type)
  so progress is visible in the console *and* persisted (A9).

---

## 3. Interfaces (public signatures + the one job of each)

```python
# manifest.py
def build_summary(records: list[ManifestRecord], seed: str) -> dict:
    """One job: derive the run summary (counts by type/status) from the records.
    Records come from the store (source of truth); the store's own summary() may back this."""

def write_manifest(records: list[ManifestRecord], out_dir: Path, seed: str) -> Path:
    """One job: write {summary, records} to out_dir/manifest.json (UTF-8, indent=2). Returns path.
    Called once, after crawl completes and store rows are read back. Synchronous json.dump
    (outside the event loop)."""

# cli.py
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """One job: define + parse the flags in §2.2."""

def build_dependencies(args) -> tuple[FetchLike, LlmClient | None, Store]:
    """One job: construct the concrete injected fetch (client.fetch_url or mock_api), the SQLite
    Store at args.db_path, and the optional google-genai client from args/env.
    Missing API key with --llm-fallback -> warn + return None client (disabled), never raise."""

def main(argv: list[str] | None = None) -> int:
    """One job: parse -> configure logging -> build deps (fetch, store, llm) -> store.init ->
    asyncio.run(crawl) -> read store rows -> write_manifest -> log summary -> store.close ->
    return exit code (0 ok). The store is opened/closed once here (lifecycle owned by the CLI)."""
```

---

## 4. Test plan (TDD — tests first, owned by the **test-author** subagent)

R5 is glue; tests are proportionate — verify the serialization contract and arg wiring, not a full
crawl (that is R4's).

**`tests/test_manifest.py`:**
1. `build_summary` counts by type + status correctly (mixed saved/failed records).
2. `write_manifest` produces valid JSON at `out_dir/manifest.json`; round-trips
   (`json.load` == expected structure); UTF-8 / Hebrew content survives (`ensure_ascii=False`).
3. Empty records → a valid manifest with zeroed summary (no crash on an empty crawl).
4. Nested `metadata` with `null` fields serializes as JSON `null`.

**`tests/test_cli.py`:**
5. `parse_args` defaults + overrides (workers, max-depth, out-dir, flags).
6. `build_dependencies` with `--llm-fallback` but **no API key** → returns `None` client + logs a
   warning (does not raise).
7. `main` happy path with a **fake `crawl`** (monkeypatched) → writes a manifest and returns 0
   (asserts the wiring calls `crawl` then `write_manifest`; no network, no real loop).

---

## 5. Key decisions & tradeoffs

- **Write once at the end** (FINDINGS §3): a single-shot crawl doesn't need incremental
  persistence; one clean `manifest.json` write is simpler and matches the spec. (Resumability /
  incremental writes → README future work.)
- **Summary derived in one function** (DRY): counts live in `build_summary`, reused by both the
  file and the console log — no parallel counting logic.
- **`cli.py` is the only concrete-wiring site** (Dependency Inversion payoff): all the DI seams
  from R2/R3/R4 converge here; the rest of the code never names a concrete client. This is what
  makes the whole app testable with fakes.
- **Sync `json.dump` post-loop is intentional, not a rule violation**: the no-blocking-IO rule is
  about calls *inside* a coroutine; the manifest write happens after `asyncio.run` returns.
- **Missing API key degrades, never crashes** (consistency with R3 A15): `--llm-fallback` without a
  key logs a warning and disables the pass.
- **`argparse`, not a config framework** (YAGNI): a few flags, nothing more.

Settled upstream — do not re-litigate: the manifest record fields, the four types, single frontier.

---

## 6. Risks / traps

- **Non-serializable objects in records** — dataclasses/`Path` must be converted (`dataclasses.asdict`
  + `str(path)`) before `json.dump`, or it raises. Test #2/#4 guard it.
- **`ensure_ascii=True` mangling Hebrew** — must pass `ensure_ascii=False` + UTF-8 encoding
  (global rule). Test #2 asserts round-trip.
- **`out_dir` not existing** — create the output tree (incl. type subfolders) before writing;
  decide whether R3 or R5 does the `mkdir` (avoid double-ownership — put dir creation in one place,
  likely a small setup step R4/R5 share). Note in review.
- **Partial run / crash mid-crawl** — `main` should still write whatever records exist (write in a
  `finally` or after `crawl` returns even on partial completion) so a long crawl isn't lost. Keep
  it simple; don't over-engineer resume.
- **API key leaking into logs** — never log the key or the full client config. Guarded in §2.3.
- **Exit code correctness** — non-zero only on a real setup error (bad args, unwritable out-dir),
  not on per-URL fetch failures (those are expected and recorded).

---

## 7. Definition of done

- [ ] `test_manifest.py` + `test_cli.py` written first by the test-author subagent (fake `crawl`,
      no network); failing vs stubs.
- [ ] `write_manifest` emits valid UTF-8 `manifest.json` (`ensure_ascii=False`, `indent=2`) with
      `{summary, records}`; dataclasses/Paths serialized; empty crawl handled.
- [ ] `build_summary` counts by type/status; reused by the console summary log (no duplicate logic).
- [ ] `cli.parse_args` exposes the §2.2 flags with sane defaults; `python -m crawler <seed>` runs.
- [ ] `build_dependencies` wires the concrete `fetch` (`client.fetch_url`/`mock_api`), the SQLite
      `Store` at `--db-path`, + optional `google-genai` client; missing key + `--llm-fallback` →
      warn + disable, no crash.
- [ ] `main` = parse → configure logging once → build deps → `store.init` → `asyncio.run(crawl)` →
      read store rows → `write_manifest` → log summary → `store.close` → correct exit code.
- [ ] Manifest is built from the **store** (source of truth); no duplicate counting logic in `cli`.
- [ ] No secrets logged; output tree created exactly once (no double-ownership with R3).
- [ ] Gemini review (`consult_gemini_with_files` on `manifest.py`, `cli.py` + tests) — focus:
      JSON serialization correctness, UTF-8, DI wiring, key handling, single logging config,
      exit codes. Findings addressed.
- [ ] `PROGRESS.md` updated; permission requested before commit.

---

## 8. Delegation (build session)

Per `CLAUDE.md`, ReAct throughout:
1. **test-author subagent** — writes `test_manifest.py` + `test_cli.py` from PRD §6/§2.2 and this
   §4, monkeypatching `crawl`. Does not write the implementation.
2. **implementer subagent** — writes `manifest.py` then `cli.py` (+ `__main__.py`) to green the
   tests without editing them; keeps `cli.py` the sole concrete-wiring site.
3. **Gemini review** — `consult_gemini_with_files` with the §7 focus list; address findings.
4. Surface findings → **ask permission** → commit ("R5: manifest writer + CLI entry point +
   logging config") → update `PROGRESS.md`.

> This closes the implementable sections. After R5, **R6 — Deliverables** (README, finalize
> `AI_WORKLOG.md`, commit transcripts) and the **§9b eval harness** (fixture site + classic-scraper
> oracle) are the remaining non-core work, each a lightweight sub-plan when we reach them.
