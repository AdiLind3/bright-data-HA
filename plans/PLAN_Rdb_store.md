# PLAN Rdb — SQLite write-through persistence (`store.py`)

_Phase 2 deep-dive for the **persistence** section. Sequenced **after R4** (needs the worker loop's
write-through points and the `ManifestRecord` shape) and **wired in R5** (manifest derives from it).
Satisfies the assignment's recommended database with the simplest thing that genuinely helps:
stdlib `sqlite3`, one local file, no server, no Docker._

---

## 1. Scope

**Builds:** `crawler/store.py` — a small store wrapping a `<out_dir>/crawler.db` SQLite file that
records the crawl's progress and results:

- what has been **visited**, what is **pending**, what **failed and why**, and the per-file
  **metadata** — the exact list the assignment's Persistence section recommends tracking.

**Does NOT build (YAGNI line):**
- **Not the dedup gate.** The in-memory `visited` set (R4) stays the synchronous check-and-add;
  SQLite is a **write-through audit/persistence layer**, written *after* the set-add, off the hot
  path. (This is the one non-negotiable constraint — see §4.)
- No resumability / resume-from-DB (README future work), no ORM, no migrations framework, no
  connection pool, no async DB driver (`aiosqlite`) — stdlib `sqlite3` via `asyncio.to_thread`.
- No second queue, no Postgres/Redis, no Docker (SQLite is embedded — a container adds nothing).

---

## 2. Design

### 2.1 Why SQLite-as-file, not Docker / not a server DB
SQLite is embedded: `import sqlite3`, one `.db` file, zero processes. It is precisely the "simple,
well-used database" the assignment praises, and being stdlib it adds **no runtime dependency**.
A Docker container would wrap a file in a server it does not need. A server DB (Postgres/Redis) is
over-engineering for a single-machine crawl — README future work.

### 2.2 The correctness constraint (loud, on purpose)
```
enqueue_if_new(nurl, depth):
    if not same_domain(...): return
    if nurl in state.visited: return
    state.visited.add(nurl)          # <-- synchronous gate, NO await, NO db call here
    queue.put_nowait((nurl, depth))
    schedule_write_through(nurl, 'pending', depth)   # fire-and-forget, via to_thread, AFTER the add
```
The visited check-and-add is **in-memory and synchronous** (CLAUDE.md §6 / PRD §11). A DB call
between the check and the add would `await` and reopen the duplicate-fetch race. So the store is
only ever written **after** the gate closes; a store write never decides dedup.

### 2.3 Blocking IO → `asyncio.to_thread`
`sqlite3` is blocking. **Every** store call runs via `asyncio.to_thread` so the event loop is never
frozen (same rule as Pillow/pypdf in R3). Writes are small and off the critical path; the crawl's
throughput is unaffected.

### 2.4 Schema (minimal, two tables)
```sql
CREATE TABLE IF NOT EXISTS urls (
    normalized_url TEXT PRIMARY KEY,
    url            TEXT,
    status         TEXT,        -- 'pending' | 'saved' | 'failed'
    http_status    INTEGER,     -- last statusCode seen (nullable)
    reason         TEXT,        -- failure reason, nullable
    depth          INTEGER,
    content_type   TEXT,
    type           TEXT,        -- html|image|video|pdf|other, nullable until processed
    path           TEXT,        -- saved file path, nullable
    size_bytes     INTEGER,
    updated_at     TEXT         -- ISO timestamp string passed in (no Date.now surprises)
);
CREATE TABLE IF NOT EXISTS metadata (
    normalized_url TEXT,        -- FK -> urls.normalized_url
    key            TEXT,        -- e.g. 'title','width','height','page_count','duration'
    value          TEXT,        -- stringified; null stored as SQL NULL
    PRIMARY KEY (normalized_url, key)
);
```
(A single `urls` table with a JSON `metadata` column is an acceptable simpler variant — decide in
review. Two tables keep per-field querying trivial; one table + JSON keeps writes to one row.)

### 2.5 Concurrency / connection strategy
- **One writer connection** owned by the store (SQLite serializes writes; a single connection with
  short transactions avoids `database is locked`). Because all writes funnel through `to_thread`
  onto that connection, use `check_same_thread=False` with an internal lock, **or** open a fresh
  short-lived connection per write (simplest, safe). Decide in review — favor simplicity.
- Enable `PRAGMA journal_mode=WAL` for smoother concurrent read (manifest) + write. Optional.

### 2.6 Failure model
A DB write failure is **logged and swallowed** — it never crashes a URL or the worker (same
resilience contract as extraction, PRD §11). The crawl's correctness does not depend on the DB
write succeeding; the in-memory state is authoritative during the run, the DB is the persistent
mirror.

### 2.7 Logging
`logging.getLogger(__name__)`; `INFO` on open/close and row counts at end; `WARNING` on a swallowed
write error (with the normalized URL as key). No secrets.

---

## 3. Interface

```python
class Store:
    def __init__(self, db_path: Path): ...
    async def init(self) -> None:
        """Create tables if absent (via to_thread). Idempotent."""
    async def mark_pending(self, normalized_url: str, url: str, depth: int, *, now: str) -> None:
        """Upsert status='pending'. Called after the synchronous visited-add (never before)."""
    async def mark_result(self, record: ManifestRecord, *, now: str) -> None:
        """Update status to 'saved'/'failed', http_status, reason, type, path, size, + metadata rows."""
    async def load_records(self) -> list[ManifestRecord]:
        """Read all rows back as records (used by R5 to build the manifest — one source of truth)."""
    async def summary(self) -> dict:
        """Counts by type/status via SELECT ... GROUP BY (used by R5 summary + console log)."""
    async def close(self) -> None: ...
```
- `now` (ISO timestamp) is **injected**, not read inside the store — keeps writes deterministic and
  test-friendly (and avoids `Date.now`-style nondeterminism).
- All methods offload the actual `sqlite3` work via `asyncio.to_thread`.

---

## 4. Test plan (TDD — tests first, owned by the **test-author** subagent)

`tests/test_store.py`, written **before** `store.py`, against a **temp-file DB** (`tmp_path`):

1. **Init idempotent:** `init()` twice → no error; tables exist.
2. **Pending → saved transition:** `mark_pending` then `mark_result(saved)` → one row, final
   `status='saved'`, path/type/size populated.
3. **Pending → failed(+reason):** `mark_result(failed, reason='exhausted:500')` → reason stored.
4. **Metadata round-trip:** save a record with `{title, width, height}` → `metadata` rows present;
   `null` metadata values stored as SQL NULL and read back as `None`.
5. **`load_records` reconstructs records** equal to what was written (drives the manifest).
6. **`summary` counts** by type + status match the written rows.
7. **Empty DB:** `load_records` → `[]`, `summary` → zeroed (no crash — manifest of an empty crawl).
8. **No blocking on the loop:** assert store methods are awaitable and the underlying `sqlite3`
   call is dispatched via `to_thread` (patch/verify), i.e. no direct sync call in the coroutine.
9. **Swallowed write error:** a forced write failure is logged and does **not** raise (resilience).

---

## 5. Key decisions & tradeoffs

- **In-memory set is the gate; SQLite is write-through** (the user's chosen shape): satisfies the
  DB recommendation without touching the graded dedup-race correctness. *This is the headline.*
- **stdlib `sqlite3` + `to_thread`, not `aiosqlite`** (YAGNI): no new dependency; the blocking-IO
  rule is already handled by `to_thread` everywhere else, so reuse it.
- **Manifest derives from the DB** (DRY, PRD §6): the store is the persistent source of truth;
  R5 reads it instead of maintaining a parallel count. In-memory `records` becomes a convenience
  mirror (keep it if DB read-back adds risk — decide in review).
- **Injected `now`** (determinism): timestamps passed in, not read inside the store.
- **Failures swallowed** (resilience): the crawl never depends on a DB write succeeding.

Settled upstream — do not re-litigate: no Docker, no server DB, no second queue, no resume.

---

## 6. Risks / traps

- **`await`ing a DB call inside the visited check-and-add** — *the* trap; reintroduces the
  duplicate-fetch race. The write-through is strictly **after** the set-add. Review inspects the
  enqueue path line-by-line (shared with R4's §6).
- **Blocking `sqlite3` on the loop** — every call via `to_thread`; test #8 guards it.
- **`database is locked`** — single writer connection or short-lived per-write connections; WAL
  mode; keep transactions tiny. Do not fan writes across many connections concurrently.
- **DB write failure crashing a URL** — must be logged + swallowed (test #9).
- **DB / manifest divergence** — since the manifest derives from the DB, they cannot disagree;
  do not also hand-count in `cli.py` (that would be a second source — DRY violation).
- **`out_dir` / db path creation** — the output tree (incl. `crawler.db`'s parent) is created once
  in the shared setup step (owned with R3/R5's `mkdir` — avoid double-ownership).

---

## 7. Definition of done

- [ ] `tests/test_store.py` written first (temp DB, no network); failing vs. a stub.
- [ ] `crawler/store.py` implements the §3 interface; every `sqlite3` call via `asyncio.to_thread`.
- [ ] Visited dedup gate remains the **in-memory synchronous set**; store writes happen only after
      the set-add (cross-checked against R4's `enqueue_if_new`).
- [ ] `mark_pending`/`mark_result` transitions, metadata round-trip (incl. `null`), `load_records`,
      `summary`, empty-DB all green.
- [ ] DB write failure logged + swallowed; no crash. Single-writer/short-connection strategy chosen.
- [ ] `logging` per §2.7; no secrets; injected `now`.
- [ ] Gemini review (`consult_gemini_with_files` on `store.py` + `test_store.py`) — focus:
      to_thread coverage, the gate-stays-in-memory invariant, locking strategy, swallowed failures,
      DRY (single count source). Findings addressed.
- [ ] `PROGRESS.md` updated; permission requested before commit.

---

## 8. Delegation (build session)

Per `CLAUDE.md`, ReAct throughout:
1. **test-author subagent** — writes `tests/test_store.py` from §4 against a temp DB. Does not write
   `store.py`.
2. **implementer subagent** — writes `crawler/store.py` to green the tests without editing them;
   every call offloaded via `to_thread`.
3. **Gemini review** — `consult_gemini_with_files` with the §7 focus list; address findings.
4. Surface findings → **ask permission** → commit ("Rdb: SQLite write-through persistence,
   test-first") → update `PROGRESS.md`.

> Cross-section note: R4 owns the **write-through call sites** (`mark_pending` after the sync
> set-add; `mark_result` after `process`/failure) and must keep the check-and-add synchronous.
> R5 owns **reading the store back** to build `manifest.json` and the console summary, and the
> `--db-path` flag. `store.py` owns only the SQL + `to_thread` offloading — one responsibility.
