# Requirements Classification

Three buckets: **Must** (spec says so, pass/fail) · **Expected-but-unstated** (senior baseline;
implied by their grading criteria) · **Nice-to-have** (name in README, build only if time).
Within Must, **[core]** = spend effort here, **[peripheral]** = knock out fast.

---

## MUST — contractually required (in the spec)

- **[core]** Accept a **seed URL** and crawl by following discovered links.
- **[core]** **Stay on the seed's domain** (exact host match) — the crawl boundary.
- **[core]** **Never visit the same URL twice** + **dedup saves** (normalized-URL key).
- **[core]** Download & save **all four types** (HTML, image, video, PDF) into
  **type-separated folders** with **collision-safe filenames**.
- **[core]** **Retry / status-code logic** — 404 & 403 permanent, 429 back-pressure,
  500 retry. *They explicitly said this is what they're testing.*
- **[core]** **Don't overwhelm the API** — bounded concurrency + global 429 back-pressure.
- **[peripheral]** **Per-type processing → manifest**: HTML (title + link count),
  image (dimensions + size), video (size + duration), PDF (pages + title). A few library
  calls — don't let it eat time.
- **[peripheral]** **Logging / progress output.** Required, cheap.
- **Deliverables:** code in their repo (commit history counts), **README** (approach,
  assumptions, improvements), **`AI_WORKLOG.md`**, **committed AI transcripts**. Zero code,
  easy to forget, easy points.

---

## EXPECTED-BUT-UNSTATED — senior baseline

Implied by *"How does it behave when things go wrong?"* and *"Is the structure sensible?"*

- **[core-important]** **Transient failures don't crash the crawler.** One bad page / one
  parser exception must not kill the run — wrap per-URL work in try/except, log, move on.
  (Spec does say "transient failures should not crash," so this straddles Must.)
- **Handle the messy real-world cases:** `Content-Type` contradicting the URL extension
  (spec explicitly warns), `body: null`, asset with no extension.
- **A couple of meaningful tests** — on the graded core (URL normalization, retry
  classification), not broad coverage.
- **Clean structure / separation of concerns** — a stated criterion; don't dump everything
  in one file.

---

## NICE-TO-HAVE — README "what I'd add with more time", build only if time

- **Database persistence.** Spec: *recommended, not required — "only add if it genuinely
  helps."* For a single-shot crawl it doesn't; in-memory visited-set + `manifest.json`
  covers the requirements. DB's real payoff is **resumability** → name it as the first
  future addition.
- **Configurable `max-depth` / `max-pages`.** Depth as a safety bound is cheap enough to be
  baseline; just don't build a config system around it (1–2 CLI args).
- **robots.txt**, politeness delays beyond back-pressure, **content-hash dedup**,
  retry-budget metrics, **resumability**, distributed/Redis queue, Scrapy migration.
  All README-only. Do **not** build.

---

## Effort allocation (the YAGNI discipline)

| Area | Effort |
|------|:------:|
| Crawl loop + concurrency + retry/back-pressure | ~60% |
| URL / domain / dedup normalization | ~15% |
| Per-type extraction + manifest | ~15% |
| README / worklog / tests | ~10% |

The most *visible* features (per-type extraction) get the **least** effort — that's the
point. Everything they grade collapses to: **correct crawl + correct failure handling +
clean structure.**
