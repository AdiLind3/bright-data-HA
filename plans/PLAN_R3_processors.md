# PLAN R3 — Processors, content routing & classification (`content.py`, `processors.py`, `llm_fallback.py`)

_Phase 2 deep-dive for roadmap item **R3**. Depends on R2 (a `FetchResult` with body + headers)
and R1 (`normalize`, for the filename slug). Test-first for routing + filenames + the LLM batch
classifier; metadata extraction is thin glue over libraries. Most **visible** feature, and (apart
from the classification design you asked for) deliberately the **least** raw effort per the
REQUIREMENTS effort table._

---

## 1. Scope

**Builds three modules:**

- `crawler/content.py` — classify a fetched response into one of four types (+ `other`) and derive
  the file extension. **Layered, fetch-once/classify-many** strategy (§2.2). Pure decision logic.
- `crawler/processors.py` — save bytes to the type folder with a collision-safe readable filename,
  extract the one required metadata field set (degrading to `null`), and return a `ManifestRecord`.
- `crawler/llm_fallback.py` — batch-classify the accumulated `other` pile in **one** few-shot
  `google-genai` call, then relabel + re-extract those files locally (no re-fetch). Feature-flagged
  and fully degrading.

**Does NOT build (YAGNI line):**
- No fetching/retry (R2), no queue/worker loop (R4), no `manifest.json` *writing* (R5 — R3 only
  produces records). The HTML processor *returns* links; R4 decides enqueueing.
- No per-asset LLM calls (cost) — LLM runs **only** on the `other` batch, at a threshold.
- No thumbnailing/transcoding/OCR/EXIF; one small field set per type (PRD §6).
- No new persisted content types — the manifest still speaks html/image/video/pdf/other.

---

## 2. Design (answers the five design questions)

### 2.1 Storage & content handling — where the bytes go
- **Filesystem, not memory.** A worker holds exactly **one** response's bytes at a time: classify
  → write to `output/<type>/<slug><ext>` → build the `ManifestRecord` → **release the bytes**.
  Nothing accumulates the payloads. (No DB — YAGNI, PRD §2.)
- **Folder layout** (PRD §6): `output/{html,images,videos,pdfs,other}/`. `other/` is a real
  staging folder so the LLM pass can relabel files by moving them between folders.
- **File writes are blocking IO** → done via `asyncio.to_thread` (consistent with the no-blocking
  rule). Read-back for re-extraction (LLM pass) also via `to_thread`.
- **Size guard:** an optional `max_content_bytes` (CLI, default e.g. 50 MB). Over the cap → save
  the file but skip in-memory metadata parsing (record `size_bytes`, other fields `null`) so a
  huge video can't blow up memory or stall a worker. Stated as a decision, not silently dropped.
- **Traceability:** every record carries `url` + `path`; `manifest.json` (R5) is the index.

### 2.2 Classification — why four, and the fetch-once/classify-many chain
- **Why only four types:** the spec *mandates* exactly HTML, image, video, PDF — that is the
  graded contract, not an arbitrary cut. Everything else is `other` (saved raw, no metadata,
  never crashes). This is deliberate scoping, documented in the README.
- **The key insight you raised — fetch is scarce, classification is cheap.** We can hit the
  endpoint for a URL only once, but the downloaded bytes are ours to inspect as many times and as
  many ways as we like. So classification is a **layered chain over already-fetched bytes**, never
  a re-fetch:
  1. **Content-Type header** (params like `; charset=utf-8` stripped) — primary.
  2. **URL extension** — fallback when the header is missing/generic (`application/octet-stream`).
  3. **Magic-byte sniff** — pure-python `filetype` (no libmagic system dep) on the leading bytes;
     catches a lying header *and* a lying/missing extension. Deterministic + unit-testable.
  4. → `other`, and the asset is **queued for the batched LLM pass**.
- **Batched LLM fallback (`llm_fallback.py`), your cost-aware design:**
  - Each `other` asset contributes a **tiny descriptor** — `{url, filename, content_type,
    ext, magic_signature, leading_hex(≈first 256B), size_bytes, saved_path}` — appended to a
    pending list in `state`. **The bytes are already on disk; only the small descriptor is held**,
    so memory stays flat even with thousands of `other` assets.
  - When the pending list hits `LLM_BATCH_SIZE` (default ~20) — and once more at end-of-run for the
    remainder — issue **one** `google-genai` call with a **few-shot** prompt (worked examples
    mapping descriptor→label) and a **structured JSON response schema** (`[{url, label}]`). One
    call per batch, not per asset → cost stays low, few-shot lifts accuracy.
  - For each returned label ≠ `other`: **move** the file `other/ → <type>/`, update the
    `ManifestRecord.type`/`path`, and run the now-appropriate local extractor on the on-disk bytes
    (still no re-fetch). Labels that stay `other` are left as-is.
  - **Feature-flagged + graceful:** off unless enabled (`--llm-fallback`) *and* an API key is
    present. If disabled, no key, or the call errors/times out → assets simply remain `other`,
    logged at `WARNING`. The LLM never blocks or crashes the crawl; the core crawl is fully correct
    without it.
  - **Client injected** (Dependency Inversion, same pattern as R2's `fetch`): tests pass a fake
    that returns canned labels — no network, deterministic.

### 2.3 Many assets on one page (100+) — throttling + memory
- Every asset is its **own frontier item** (R4), so 100 assets = 100 queue entries drained by the
  **bounded ~5-worker pool** — never 100 concurrent fetches, and global 429 back-pressure still
  applies. R3 is memory-conscious (process → write → release); **R4 owns the throttling.** This is
  the R3↔R4 seam, made explicit so neither side double-manages concurrency.

### 2.4 Failure model (fetch-once, classify/extract-many)
- **Fetch once** (R2 already guarantees no repeat endpoint hit). Everything after is local and
  retry-safe on the saved bytes.
- **Classification failure** → next layer in the chain; ultimately `other` (never an exception).
- **Extraction failure** (synthetic/corrupt bytes from the mock, or a huge file) → that metadata
  field is `null`, the file is still saved, `status="saved"`, logged at `WARNING`. A bad parse
  **never** kills the URL or the worker (feeds A10 resilience).
- **Save failure** (disk error) → `status="failed"`, logged at `ERROR`, worker continues.

### 2.5 Logging (CLAUDE.md mandate — `logging` module, was missing)
- A module-level `logging.getLogger(__name__)` in each of the three modules. The **normalized URL
  is the correlation key** on every line.
- `INFO`: one line per asset — classify decision (`type`, which layer decided it) + save path.
- `INFO`: LLM batch — "flushing N `other` descriptors", "relabeled K/N".
- `WARNING`: metadata degraded to `null`; LLM disabled/no-key/failed → assets left `other`.
- `ERROR`: save failure.
- No secrets logged (no API key). Level configurable via R5's CLI.

---

## 3. Interfaces (public signatures + the one job of each)

```python
# content.py
ContentType = Literal["html", "image", "video", "pdf", "other"]

def classify(body: bytes | None, headers: Mapping[str, str], url: str) -> tuple[ContentType, str]:
    """One job: (type, ext) via the layered chain — header -> extension -> magic-byte sniff -> other.
    Content-Type params stripped; sniff uses `filetype` on `body`. Pure, no IO, never raises."""

# processors.py
def build_filename(url: str, ext: str, used_slugs: set[str]) -> str:
    """Readable, collision-safe filename from the normalized URL (PRD §6). No hash; numeric
    suffix only on a real slug clash tracked via used_slugs."""

async def process(result: FetchResult, out_dir: Path, state: State, *, max_content_bytes: int) -> ManifestRecord:
    """Route -> save bytes -> extract metadata -> ManifestRecord. Blocking parsers/writes via
    asyncio.to_thread; extraction failures degrade to None. `other` assets: save + register a
    descriptor in state for the batched LLM pass. HTML returns discovered links on the record."""

# llm_fallback.py
async def classify_other_batch(descriptors: list[OtherDescriptor], client, *, few_shot) -> dict[str, ContentType]:
    """One job: one few-shot google-genai call classifying a batch of `other` descriptors.
    Returns {url: label}. `client` injected (mockable). Returns {} on disable/no-key/error."""

async def relabel_and_reextract(labels, records, out_dir, state) -> None:
    """Move relabeled files other/ -> <type>/, update records, re-run local extractors on on-disk
    bytes (no re-fetch). Idempotent; failures logged, never raised."""
```

Per-type **extractors** (private in `processors.py`, one job each, each wrapped → `None` on
failure): `_html_meta` (+links), `_image_meta` (Pillow), `_video_meta` (pymediainfo/ffprobe),
`_pdf_meta` (pypdf). `ManifestRecord` and `OtherDescriptor` dataclasses live in the shared home
chosen by R4 (see cross-section note).

---

## 4. Test plan (TDD — tests first, owned by the **test-author** subagent)

**`test_content.py` — `classify` layered chain (A11/A5):**
1. `text/html` on a `.png` URL → `("html",".html")` (header wins).
2. `image/png` on a `.html` URL → `("image",".png")`.
3. `application/pdf`→pdf; `video/mp4`→video.
4. Missing header → URL extension (`.jpg`→image).
5. Generic `application/octet-stream` + real PNG magic bytes → **sniff** → image (header+ext both
   useless, magic saves it).
6. `Content-Type: text/html; charset=utf-8` → param stripped → html.
7. Unknown header, no ext, unrecognized bytes → `other`.

**`test_filenames.py` — `build_filename` (A5):** two pages' `logo.png` → distinct slugs; slug
clash → `-2`; empty path → `x.com_index`; query preserved + unsafe chars replaced + length capped;
non-ASCII/Hebrew segment stays UTF-8-safe and never raises.

**`test_processors.py` — extraction degradation (A8/A10):** real 1×1 PNG → dims; tiny PDF →
`page_count>=1`; **garbage bytes routed as image → fields `None`, `status="saved"`, no exception,
file written**; HTML → title + link_count + links returned; over-size file → parsing skipped,
`size_bytes` recorded.

**`test_llm_fallback.py` — batched fallback (new):**
- descriptor built with `leading_hex`/magic/headers correctly from bytes.
- batch flushes at `LLM_BATCH_SIZE` and once at end-of-run for the remainder.
- **injected fake client** returns canned labels → files move `other/→<type>/`, records updated,
  re-extraction runs.
- **disabled / no key / client raises → returns `{}`, assets stay `other`, no crash** (degradation).
- one call per batch (assert the fake client is called once per flush, not per asset).

Fixtures (tiny, committed) under `tests/fixtures/`: 1×1 PNG, 1-page PDF, small HTML.

---

## 5. Key decisions & tradeoffs

- **Route by Content-Type, then extension, then magic bytes** (PRD §6 + your call): each layer is
  local and free on already-fetched bytes; magic-byte sniff (`filetype`, pure-python — no libmagic
  system dep) closes the "header AND extension both lie" gap deterministically.
- **LLM only on the batched `other` pile** (your cost design): one few-shot structured call per
  ~20 assets, not per asset — cost-bounded, accuracy-lifted, and **entirely optional**: the crawl
  is correct with it off. Uses `google-genai` (per global rule; not the deprecated package).
- **Readable slug filename, no hash** (PRD §6): unique-by-construction from the normalized key,
  human-findable, suffix only on clash.
- **Degrade-to-null everywhere; blocking work via `to_thread`** (PRD §11): correctness under
  synthetic bytes + protects the event loop.
- **Inject the LLM client** (DI, mirrors R2): keeps `llm_fallback` unit-testable with a fake.

Settled upstream — do not re-litigate: the four graded types, the manifest field set, folder layout.

---

## 6. Risks / traps

- **Blocking parser/write on the loop** — headline trap; every Pillow/pypdf/ffprobe call *and*
  every file read/write via `to_thread`. Review checks each site.
- **Extraction/relabel exception escaping** — each extractor and the relabel step wrapped; failure
  → logged + `null`/left-`other`, never raised. Tests guard it.
- **LLM cost/latency creep** — enforce batching + threshold; never per-asset; feature-flag off by
  default; hard-cap batch size. A failed/slow call must not block the crawl (fire the flush, but
  the core run never awaits it on the critical path longer than a bounded timeout).
- **Holding bytes for the batch** — do **not**; hold only small descriptors, bytes live on disk.
  Guards the memory blow-up your 100+-asset question flagged.
- **File-move race on relabel** — relabel runs as an orchestrated pass (R4 triggers it), not from
  many workers at once, to avoid concurrent moves of the same file; keep moves idempotent.
- **`ffprobe` absent on grader box** → prefer `pymediainfo`; missing tool → `duration=None`, size
  still recorded, never a hard failure. README note.
- **Content-Type params / non-ASCII paths** — strip params before mapping; UTF-8-safe, total slug
  sanitization (never raises).

---

## 7. Definition of done

- [ ] `test_content.py`, `test_filenames.py`, `test_processors.py`, `test_llm_fallback.py` written
      first by the test-author subagent (with a fake LLM client + tiny fixtures); failing vs stubs.
- [ ] `classify` = header→ext→magic-sniff→other, params stripped; all §4 cases green.
- [ ] `build_filename` readable, collision-safe, length-capped, UTF-8-safe; no hash.
- [ ] `process` saves to the right folder, returns `ManifestRecord`, HTML returns links, size guard
      honored; `other` assets register descriptors.
- [ ] `llm_fallback` batches at threshold + end-of-run, one injected-client call per batch, relabels
      + re-extracts locally, and **degrades to `{}` (assets stay `other`) on disable/no-key/error**.
- [ ] Every blocking parser/write offloaded via `to_thread`; no blocking call in a coroutine.
- [ ] `logging` in all three modules per §2.5 (URL as correlation key; no secrets).
- [ ] Gemini review (`consult_gemini_with_files` on the three modules + four test files) — focus:
      to_thread coverage, degradation, header-first+sniff routing, filename safety, LLM batching +
      graceful-off, logging. Findings surfaced and addressed.
- [ ] `PROGRESS.md` updated; permission requested before commit.

---

## 8. Delegation (build session)

Per `CLAUDE.md`, ReAct throughout:
1. **test-author subagent** — writes the four test files + commits tiny fixtures, from PRD §6 and
   this plan's §4. Does not write the implementation.
2. **implementer subagent** — writes `content.py` → `processors.py` → `llm_fallback.py` to green
   the tests without editing them; offloads every blocking call; injects the LLM client.
3. **Gemini review** — `consult_gemini_with_files` with the §7 focus list; address findings.
4. Surface findings → **ask permission** → commit, split by concern:
   "R3a: content routing + magic-sniff + filenames", "R3b: processors + metadata extraction",
   "R3c: batched LLM `other`-classifier fallback" → update `PROGRESS.md`.

> Cross-section note: `ManifestRecord` **and** `OtherDescriptor` live in **one** shared home
> (`models.py` or `manifest.py`) consumed by R3/R4/R5 — DRY, decided in R4's plan; R3 references,
> never duplicates. R4 owns the *triggers* for the LLM batch flush (threshold during the run +
> final flush at drain) and the single-threaded relabel pass; R3 owns the classifier + relabel
> *logic*. Keep that seam explicit so throttling and file-moves aren't double-managed.
