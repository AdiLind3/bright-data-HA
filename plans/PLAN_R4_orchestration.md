# PLAN R4 — Orchestration (`crawler.py`, `state.py`, `models.py`)

_Phase 2 deep-dive for roadmap item **R4**. Fan-in from R1 (`normalize`/`same_domain`), R2
(`fetch_with_retry`), R3 (`process` + links + the `other`-batch classifier). This is the other
half of the graded core — the frontier, the worker pool, the visited-set dedup, global 429
back-pressure, and clean termination. The asyncio traps concentrate here._

---

## 1. Scope

**Builds:**
- `crawler/crawler.py` — the orchestrator: seed the frontier, run N worker coroutines, dedup at
  enqueue time, honor global `pause_until`, trigger the `other`-batch LLM flush, terminate
  cleanly, hand the collected records to the manifest writer (R5).
- `crawler/state.py` — the shared mutable state object: `visited` set, `pause_until`, `used_slugs`
  filename registry, pending `other` descriptors, and the accumulating records list. (Introduced
  minimally in R2; this section completes it.)
- `crawler/models.py` — the shared dataclasses `ManifestRecord` and `OtherDescriptor` (one home,
  DRY; referenced by R3/R4/R5).

**Does NOT build (YAGNI line):**
- No retry/backoff logic (R2), no classification/extraction/filename logic (R3), no `manifest.json`
  file writing or CLI parsing (R5). R4 *calls* those; it does not reimplement them.
- No priority frontier, no politeness scheduler, no per-host queues, no persistence/resume, no
  distributed queue (PRD §2 out-of-scope). One in-memory `asyncio.Queue`, FIFO.
- No thread pool of its own — concurrency is N `asyncio` worker coroutines, nothing more.

---

## 2. Design (the orchestration model)

### 2.1 Single frontier + content routing
One `asyncio.Queue` holds `(url, depth)` for **every** URL — pages and assets alike. What makes an
asset an asset is the `Content-Type` discovered *after* fetching (R3); only HTML responses feed
new links back into the frontier. This single-queue model is what keeps the code small (FINDINGS §3).

### 2.2 A worker's loop (one URL's journey)
```
while running:
    honor global pause_until (await asyncio.sleep until it, if set)   # 429 back-pressure
    (url, depth) = await queue.get()
    try:
        result = await fetch_with_retry(url, fetch, state)            # R2
        if result.ok:
            record = await process(result, out_dir, state, ...)       # R3: save + extract
            state.records.append(record)
            await store.mark_result(record, now=iso_now())            # Rdb: write-through (to_thread)
            maybe_flush_other_batch(state)                            # trigger LLM pass at threshold
            if record.type == "html" and depth < max_depth:
                for link in record.links:
                    enqueue_if_new(normalize(link, base=url), depth+1) # dedup at enqueue (§2.3)
        else:
            failed = failed_record(url, result)
            state.records.append(failed)                              # log + record, never crash
            await store.mark_result(failed, now=iso_now())            # Rdb: persist the failure+reason
    except Exception:
        log.exception(...)                                            # last-resort guard; keep going
    finally:
        queue.task_done()                                            # ALWAYS, matched to get()
```

### 2.3 Dedup at enqueue time — the synchronous check-and-add
```
def enqueue_if_new(nurl, url, depth):
    if not same_domain(nurl, seed):   return   # crawl boundary
    if nurl in state.visited:         return   # already seen
    state.visited.add(nurl)                     # <-- NO await / NO db call between check and this add
    queue.put_nowait((nurl, depth))             # mark-visited and enqueue together
    schedule_pending_write(nurl, url, depth)    # AFTER the gate: fire-and-forget store.mark_pending
```
Checking `visited` at **enqueue** (not dequeue) time is the single most important correctness
choice — otherwise the same URL sits in the queue N times before any worker looks at it
(FINDINGS §4.1). The check-and-add is **synchronous**: no `await` may separate `if nurl not in
visited` from `visited.add(nurl)`, so no two workers can both pass the check (FINDINGS §4 asyncio
pitfall). `put_nowait` (unbounded queue) keeps it await-free.

**Persistence never touches the gate (Rdb seam).** `enqueue_if_new` stays a plain sync function.
The `store.mark_pending` write-through is fired **after** the set-add via `schedule_pending_write`
(an `asyncio.create_task` / fire-and-forget onto `to_thread`) — it is *not* awaited inside the
critical section. The in-memory `visited` set is the dedup gate; SQLite is a write-through mirror
only. Routing the check-and-add through an `await`ed DB call would reopen the duplicate-fetch race
and is explicitly forbidden (PRD §11 / PLAN_Rdb §2.2).

### 2.4 Global 429 back-pressure
`state.pause_until` is a shared timestamp. R2 advances it on 429 (`max(now+wait, pause_until)`);
**every worker reads it at the top of its loop** and sleeps until it before the next fetch. One
knob slows the whole crawler — the literal "don't overwhelm the API" requirement (FINDINGS §2).

### 2.5 Termination
Seed → `enqueue_if_new(normalize(seed), 0)`. Start N workers with `asyncio.create_task`. Wait on
`await queue.join()` (returns when every enqueued item has a matching `task_done()` → frontier
drained). Then: **final `other`-batch flush** (classify the remainder), then cancel the worker
tasks and `await asyncio.gather(*workers, return_exceptions=True)`. Hand `state.records` to R5.

### 2.6 The `other`-batch LLM flush trigger (R3 seam)
R4 **owns the triggers**, R3 owns the logic. `maybe_flush_other_batch` fires
`classify_other_batch` + `relabel_and_reextract` (R3) when `len(state.pending_other) >=
LLM_BATCH_SIZE`, and a final flush runs once after `queue.join()`. Relabel runs as a **single
orchestrated pass** (not from many workers) so files never get moved concurrently. If the flag is
off/no-key, the trigger is a no-op. The relabel/flush must not deadlock the crawl — it runs
between/after fetches, bounded by a timeout, and its failure is logged and swallowed.

### 2.7 Logging (CLAUDE.md mandate)
`logging.getLogger(__name__)` in `crawler.py`. `INFO`: run start (seed, workers, max_depth),
per-URL dequeue/outcome (normalized URL as key), batch flushes, and a **final summary** (visited
count, saved by type, failed count, `other` relabeled). `WARNING`/`ERROR` propagate from R2/R3.
A lightweight periodic progress line (every K processed) satisfies "see what's happening" (A9).

---

## 3. Interfaces (public signatures + the one job of each)

```python
# models.py
@dataclass
class ManifestRecord: url: str; normalized_url: str; type: str; path: str | None; \
    status: str; content_type: str | None; size_bytes: int | None; \
    metadata: dict; links: list[str]                       # links populated for HTML only
@dataclass
class OtherDescriptor: url: str; saved_path: str; content_type: str | None; \
    ext: str; magic_signature: str | None; leading_hex: str; size_bytes: int

# state.py
@dataclass
class State:
    visited: set[str] = field(default_factory=set)
    pause_until: float = 0.0
    used_slugs: set[str] = field(default_factory=set)
    pending_other: list[OtherDescriptor] = field(default_factory=list)
    records: list[ManifestRecord] = field(default_factory=list)
    # small sync helpers only; no IO, no async

# crawler.py
async def crawl(seed: str, fetch, *, out_dir: Path, workers: int = 5,
                max_depth: int = 3, max_content_bytes: int = 50_000_000,
                llm_client=None, store=None) -> list[ManifestRecord]:
    """One job: run the crawl to completion and return the collected records.
    Owns the queue, worker pool, dedup, back-pressure, batch-flush triggers, and termination.
    `fetch`, `llm_client`, and `store` are injected (Dependency Inversion; mock/real swappable).
    `store` (Rdb) receives write-through updates AFTER the synchronous visited-add — never inside
    the check-and-add. A no-op/None store is valid (the crawl is correct without persistence)."""
```

`crawl` returns the records; **writing `manifest.json` is R5's job** (kept separate — SRP).

---

## 4. Test plan (TDD — tests first, owned by the **test-author** subagent)

Orchestration is integration-flavored; keep tests **behavioral and deterministic** by injecting a
fake `fetch` (scripted per-URL responses, R2's pattern) and a small in-memory fixture link graph.
Per PRD §9 we *skip* exhaustive end-to-end coverage, but a few sharp orchestration tests earn
their keep:

1. **Dedup:** a graph where page A links to B twice and B links back to A → each normalized URL is
   fetched **exactly once** (assert call counts on the fake fetch).
2. **Domain boundary:** an off-domain link is **never** fetched; an on-domain one is.
3. **Depth bound:** with `max_depth=1`, depth-2 links are not enqueued.
4. **Termination:** a finite graph → `crawl` returns (doesn't hang); every `get()` matched by
   `task_done()` (no `queue.join()` hang).
5. **Resilience:** a URL whose fetch returns failure, and one whose `process` raises → the run
   still completes and records the rest (A10).
6. **Back-pressure:** a fake fetch that returns 429 once → `pause_until` is advanced and subsequent
   fetches occur after it (assert ordering/timing via injected clock).
7. **Batch-flush trigger:** enough `other` assets to cross `LLM_BATCH_SIZE` → the injected
   `llm_client` is invoked; with `llm_client=None` → never invoked, assets remain `other`, run
   still completes.

`test_state.py` (light): visited check-and-add is synchronous; `used_slugs` disambiguation;
`pending_other` accumulation.

---

## 5. Key decisions & tradeoffs

- **Check `visited` at enqueue, add synchronously** (FINDINGS §4.1 + asyncio pitfall): the crux of
  correctness; prevents duplicate queue entries and the check-and-add race in one stroke. No lock
  needed *because* the critical section never awaits.
- **Unbounded `asyncio.Queue` + `put_nowait`** — keeps enqueue await-free (supports §2.3) and a
  single-site crawl's frontier is naturally bounded by `visited`. (A bounded queue would add
  `await put`, reintroducing the race window — deliberately avoided.)
- **`queue.join()` + `task_done()` for termination** (BEST_PRACTICES idiom 3): the clean
  "frontier drained" signal; every `get()` matched by `task_done()` in a `finally`.
- **Inject `fetch` and `llm_client`** (DI, mirrors R2/R3): the whole orchestrator is testable with
  fakes, no network.
- **R4 triggers, R3 logic** for the LLM batch (SRP seam): throttling + single-pass relabel live
  with orchestration; classification lives with content.
- **~5 workers, no token bucket** (BEST_PRACTICES): at this concurrency, back-pressure + backoff is
  sufficient; anything more is over-engineering.

Settled upstream — do not re-litigate: async-not-threads, exact-host domain, the retry policy.

---

## 6. Risks / traps (the asyncio-heavy section)

- **`await` between visited check and add** — reintroduces the duplicate-fetch race. *The* trap.
  Review inspects `enqueue_if_new` line-by-line; keep it a plain sync function.
- **Missing `task_done()`** → `queue.join()` hangs forever. Put it in a `finally` so every path
  (success, failure, exception) calls it exactly once (BEST_PRACTICES).
- **Double `task_done()`** → `ValueError`/premature join. Exactly one per `get()`.
- **Blocking call sneaking onto the loop** — any sync IO in the worker (a stray `time.sleep`, a
  non-`to_thread` parser) collapses concurrency to 1 silently. Guarded in R2/R3; re-checked here.
- **Workers hanging on empty queue after drain** — cancellation must be explicit after
  `queue.join()`; workers block on `queue.get()` otherwise. Cancel + `gather(return_exceptions)`.
- **Unhandled worker exception killing a task** — one worker dying silently shrinks the pool.
  Wrap the per-URL body in try/except (log + continue); never let the loop exit on a per-URL error.
- **Batch-flush deadlock/latency** — the LLM pass must not stall the whole crawl; bounded timeout,
  runs off the critical path, failure swallowed (assets stay `other`).
- **`normalize` drift** — every enqueue key must come from R1's `normalize` (single dedup key);
  review confirms no other key-building path exists.
- **DB write inside the gate** — the `store.mark_pending` write-through must fire **after** the
  synchronous `visited.add`, never between the check and the add (that would `await` and reopen the
  race). `enqueue_if_new` stays a plain sync function; persistence is fire-and-forget. A DB write
  failure is logged and swallowed — it never crashes a URL (PLAN_Rdb §2.6).

---

## 7. Definition of done

- [ ] `test_crawler.py` + `test_state.py` written first by the test-author subagent (fake fetch,
      fake llm_client, in-memory graph, injected clock); failing vs stubs.
- [ ] `models.py` holds the two shared dataclasses; R3/R5 import from here (no duplication).
- [ ] `crawl` seeds, runs N workers, dedups at enqueue with a synchronous check-and-add, honors
      `pause_until`, bounds by `max_depth`, triggers batch flush + final flush, terminates via
      `queue.join()` then cancels workers, and returns `records`.
- [ ] Every `queue.get()` matched by exactly one `task_done()` in a `finally`; no `await` in the
      visited check-and-add; no blocking call in a worker.
- [ ] Per-URL failures/exceptions are logged and recorded; the run always completes on a finite
      graph.
- [ ] `logging` per §2.7 including the final summary line; URL as correlation key.
- [ ] Gemini review (`consult_gemini_with_files` on `crawler.py`, `state.py`, `models.py` +
      tests) — focus: the check-and-add race, task_done matching, termination/cancellation, no
      blocking on the loop, back-pressure ordering, batch-flush safety. Findings addressed.
- [ ] `PROGRESS.md` updated; permission requested before commit.

---

## 8. Delegation (build session)

Per `CLAUDE.md`, ReAct throughout:
1. **test-author subagent** — writes `test_crawler.py` + `test_state.py` from PRD §7 + this §4,
   using fakes and an in-memory graph. Does not write the orchestrator.
2. **implementer subagent** — writes `models.py` → `state.py` → `crawler.py` to green the tests
   without editing them; keeps the check-and-add synchronous and every `get()` matched.
3. **Gemini review** — `consult_gemini_with_files` with the §7 focus list (heavy on the asyncio
   traps); address findings.
4. Surface findings → **ask permission** → commit ("R4: async frontier, workers, dedup,
   back-pressure, termination") → update `PROGRESS.md`.

> Cross-section note: `crawl` returns `list[ManifestRecord]`; R5 (`manifest.py`) builds
> `manifest.json` from the **`store` rows** (persistent source of truth) and `cli.py` parses args +
> wires the injected deps. The injected `fetch` is R2b's `client.fetch_url` or R0's `mock_api`; the
> injected `llm_client` is `google-genai` or a fake; the injected `store` is Rdb's SQLite `Store`
> (or `None`). Keep those injection seams clean so R5's CLI just wires concrete implementations in.
> R4 owns the write-through **call sites** (`mark_pending` after the set-add, `mark_result` after
> process/failure); Rdb owns the SQL + `to_thread`.
