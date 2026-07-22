# PLAN R1 — Pure URL core (`urls.py`)

_Phase 2 deep-dive for roadmap item **R1**. Depends on RP (PRD §5) and R0 (scaffolding).
Test-first. This is the graded dedup core — small surface, high value._

---

## 1. Scope

**Builds:** one module, `crawler/urls.py`, containing two pure functions that are the single
source of truth for the dedup key and the crawl boundary:

- `normalize(url, base=None)` — canonicalize a URL into the one dedup key.
- `same_domain(url, seed)` — exact-host membership test for the crawl boundary.

**Does NOT build (YAGNI line):**
- No URL *fetching*, no IO, no async — these are pure string functions.
- No robots.txt, no path-prefix scoping, no `www`-stripping / subdomain folding, no query-param
  sorting or canonical-param dropping, no percent-encoding normalization beyond what `urllib`
  already gives. (`same_domain` is **exact host**, per PRD §5 — deliberately not "registrable
  domain".)
- No link *extraction* (that is R3/R4's HTML processor); `normalize` only canonicalizes a URL it
  is handed. Resolving relative → absolute links via `base` is included because the extractor
  needs it, but finding the links is not this module's job.

---

## 2. Interfaces (public signatures + the one job of each)

```python
def normalize(url: str, base: str | None = None) -> str:
    """Canonicalize `url` into the single dedup key.

    One job: produce the string used for BOTH the visited-check and same_domain.
    - If `base` is given, resolve a relative `url` against it (absolute URLs ignore base).
    - Lowercase scheme and host; strip the fragment (#...); keep the query as-is;
      leave the trailing slash untouched (/a != /a/).
    Returns the normalized absolute URL.
    """

def same_domain(url: str, seed: str) -> bool:
    """True iff `url`'s host exactly equals `seed`'s host (both normalized, lowercased).

    One job: the crawl-boundary predicate. Exact host match — no subdomain folding.
    """
```

Notes:
- Both operate on already-normalized hosts; `same_domain` normalizes internally so callers can
  pass raw or normalized URLs safely (idempotence — see §3).
- Implementation leans on `urllib.parse` (`urlsplit`, `urljoin`, `urlunsplit`) — stdlib, no deps.

---

## 3. Test plan (TDD — tests first, owned by the **test-author** subagent)

`tests/test_urls.py`, written **before** `urls.py`. The test-author subagent writes these from
PRD §5 only (does not see the implementation). Cases:

**`normalize`**
1. **Fragment stripped:** `http://x.com/a#frag` → `http://x.com/a`.
2. **Trailing slash preserved (distinct):** `normalize("http://x.com/a") != normalize("http://x.com/a/")`.
3. **Host lowercased:** `http://X.COM/A` → host `x.com`, path case preserved (`/A` stays `/A`).
4. **Scheme lowercased:** `HTTP://x.com` → `http://x.com`.
5. **Query preserved:** `http://x.com/p?b=2&a=1` keeps `?b=2&a=1` verbatim (no sorting/dropping).
6. **Relative resolved against base:** `normalize("../c", base="http://x.com/a/b")` →
   `http://x.com/c`.
7. **Absolute ignores base:** `normalize("http://y.com/z", base="http://x.com")` → `http://y.com/z`.
8. **Idempotence:** `normalize(normalize(u)) == normalize(u)` for each case above.

**`same_domain`**
9. **Exact host true:** `same_domain("http://x.com/a", "http://x.com")` → `True`.
10. **Subdomain rejected:** `same_domain("http://www.x.com/a", "http://x.com")` → `False`.
11. **Different host false:** `same_domain("http://y.com", "http://x.com")` → `False`.
12. **Host-casing robust:** `same_domain("http://X.com", "http://x.COM")` → `True`.
13. **Path/query never affects the verdict:** same host, wildly different path/query → `True`.

Edge cases to lock: empty path (`http://x.com` — decide `""` vs `"/"`, assert whichever the
canonical form yields and stay consistent, since it feeds filename `index` handling in R3), and
default-port stripping is **out of scope** unless a test says otherwise (keep it minimal).

---

## 4. Key decisions & tradeoffs (only what matters here)

- **Exact host, not registrable domain** (PRD §5 / FINDINGS decision #4): `www.x.com` is a
  *different* site by our rule. Simpler, matches the spec's "same domain as the seed," and is
  fully testable. Tradeoff: a site that mixes apex and `www` would be under-crawled — noted as a
  deliberate, documented choice (README), not a bug.
- **Keep the query, strip only the fragment** (decision #6): fragments are client-side and never
  change the fetched bytes; queries can. Dropping query params would risk collapsing distinct
  resources — out of scope.
- **Trailing slash left as-is** (decision #6): collapsing `/a` and `/a/` guesses server routing
  we can't know. Treating them as distinct is safe and predictable.
- **`base` param on `normalize`**: the HTML extractor (R3/R4) yields relative hrefs; giving
  `normalize` the resolve step keeps *all* URL canonicalization in one function (DRY) instead of
  scattering `urljoin` calls through the crawler.

Settled upstream — do **not** re-litigate: language (Python), async model, the status map.

---

## 5. Risks / traps

- **Two normalize call sites drifting** — the whole dedup guarantee rests on `normalize` being
  the *only* key producer. Risk: R4 accidentally builds a visited key some other way. Mitigation:
  this module is the only place that canonicalizes; code review checks every visited-key path
  goes through `normalize`.
- **Idempotence bug** — if `normalize` isn't a fixed point, the same resource can get two keys.
  Test #8 guards it explicitly.
- **`urljoin` surprises** — relative resolution has corner cases (`..` past root, protocol-relative
  `//host/x`, empty segments). Tests #6/#7 pin the ones we rely on; anything exotic is out of scope.
- **Host-casing leak into `same_domain`** — comparing raw hosts would reject `X.com` vs `x.com`.
  Mitigation: `same_domain` normalizes internally (test #12).

No asyncio traps here — this module is synchronous and pure by design (that is the point of
isolating it).

---

## 6. Definition of done

- [ ] `tests/test_urls.py` exists first, written by the test-author subagent from PRD §5, and
      **fails** against an empty/stub `urls.py`.
- [ ] `crawler/urls.py` implements `normalize` + `same_domain`; all §3 cases green.
- [ ] No imports beyond the stdlib (`urllib.parse`); no IO, no async, no third-party deps.
- [ ] Functions carry docstrings stating their one job; names match PRD §3 module contract.
- [ ] Gemini review (per-unit, `consult_gemini_with_files` on `urls.py` + `test_urls.py`) run;
      findings surfaced and addressed. Focus: purity, idempotence, exact-host correctness, DRY
      (single key producer).
- [ ] `PROGRESS.md` updated (Done: R1; In progress: next section; Next step accurate).
- [ ] Permission requested before any commit.

---

## 7. Delegation (how R1 gets implemented in the build session)

Per `CLAUDE.md`, ReAct throughout:
1. **test-author subagent** — writes `tests/test_urls.py` from PRD §5 (Reason about edge cases →
   Act: write one test group → Observe: it fails for the right reason → repeat). Does not write
   `urls.py`.
2. **implementer subagent** — writes `crawler/urls.py` to green the tests without editing them
   (if a test looks wrong, flags it back — does not silently change it).
3. **Gemini review** — `consult_gemini_with_files` on the two files with the §5 checklist; then
   address findings.
4. Surface findings → **ask permission** → commit (small, one concern: "R1: URL normalize +
   same_domain, test-first") → update `PROGRESS.md`.
