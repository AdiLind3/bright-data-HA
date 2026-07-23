# Claude.ai (web) planning session

Source: https://claude.ai/share/7efc3e7d-c419-4077-8161-578e3be02424 (copy-pasted by the user,
since claude.ai has no session-export API — see `ai-transcripts/README.md`).

This is the earliest planning conversation for the project: the initial architecture design
(module map, per-URL walkthrough, the key design decisions) followed by a request to produce the
planning artifacts that seeded the repo's `plans/` directory and `CLAUDE.md`.

---

### Assistant

Here's the design. I'll give you the module map, then walk one URL through the whole system, then the handful of decisions that actually matter — and flag the asyncio pitfall that sinks most first attempts.

**Module map**

```
crawler/
├── cli.py          # entry: parse seed, max_depth, workers, out_dir → run()
├── crawler.py      # orchestration: frontier, worker pool, termination
├── fetcher.py      # fetch_with_retry() — wraps the black-box endpoint + retry/backoff
├── mock_api.py     # OUR stub of fetchUrl for testing (the assignment's endpoint is fictional)
├── urls.py         # normalize(), same_domain() — pure functions, the dedup core
├── content.py      # classify by Content-Type → route to the right processor
├── processors.py   # html / image / video / pdf: save file + extract metadata
├── manifest.py     # accumulate records, write manifest.json once at the end
└── state.py        # visited set + global pause_until (shared backpressure)
tests/
├── test_urls.py    # normalization + domain matching  ← highest-value tests
└── test_fetcher.py # retry classification against a fake fetch
```

That's it. `processors.py` is four small functions, not a package — don't split it further. The split that earns its keep is isolating `urls.py` and `fetcher.py`, because those hold the two things they're grading (dedup correctness and failure handling) and both are pure enough to unit-test without a network.

**One URL's journey through the system**

1. Seed in. CLI normalizes the seed, puts `(url, depth=0)` in the frontier, and adds the normalized URL to the visited set.
2. A worker dequeues `(url, depth)` and calls `fetch_with_retry(url)`.
3. Fetch + classify. The response comes back; the worker looks at the `Content-Type` header (not the URL extension) to decide what it got.
4. Route to a processor. HTML → parse. Image/video/PDF → save + extract. Each processor writes the file into its type folder and returns a metadata record.
5. Only HTML contributes links. The HTML processor returns discovered URLs. For each: normalize → is it same-domain? → is it unvisited? → is depth+1 ≤ max_depth? If all yes, add to visited and enqueue `(url, depth+1)`.
6. Record the metadata in the manifest, call `task_done()`, loop.
7. Termination: `await queue.join()` unblocks when every enqueued item has been marked done; then stop the workers and write `manifest.json`.

The elegant part: one frontier holds every URL — pages and assets alike. There's no separate "page queue" vs "asset queue." What makes an image an image is the `Content-Type` you discover after fetching, and only HTML responses feed new URLs back in. That single-frontier + content-routing model is why the code stays small.

**The decisions that actually matter**

1. Check visited at enqueue time, not dequeue time. If you only check when pulling from the queue, the same URL can sit in the frontier five times (five pages linked to it) before any worker processes it — you've already lost the "never fetch twice" guarantee in spirit and wasted queue space. Add-to-visited and add-to-frontier happen together, atomically. This is the single most common crawler bug.

2. Normalized URL is the one dedup key, produced by one function. `normalize()` lowercases the host, strips the fragment, keeps the query, leaves the trailing slash as-is. Every comparison — visited-check, domain-check — runs on normalized output. If normalization lives in two places, they'll drift and you'll get double-fetches. One function, called everywhere.

3. Route by Content-Type, derive the extension from it. The assignment explicitly warns the extension can lie. So `content.py` maps the MIME type → processor and → file extension (`image/png` → `.png`), falling back to the URL's extension only if the header is missing/generic. This directly answers a thing they said they're testing.

4. Filename = sanitized-name + short URL-hash + extension; manifest maps it back. Two pages both link `logo.png` → you save `logo_a1b2c3d4.png` and `logo_e5f6g7h8.png`, no collision, and the manifest record for each stores the original source URL. Collision-avoidance and traceability solved in one move — both things the spec asks for.

5. Retry lives inside `fetch_with_retry`, as an inline loop — not a requeue. This is a refinement of what we discussed. Inline is cleaner than requeuing because each URL's lifecycle stays in one place and you don't have to reconcile `task_done()` accounting for requeued items:
   - `200` → return the response.
   - `404` / `403` → return a permanent-failure marker immediately, no retry.
   - `429` → set the global `pause_until` (honor `Retry-After`, else capped backoff), sleep, retry the same URL. Because it's global, every worker sleeps at its next fetch — the whole crawler slows, which is the point.
   - `500` → per-request capped backoff with jitter, retry up to ~4 times, then mark failed. A 500 is about that one request, so it stays local.

   The global-vs-local split (429 slows everyone, 500 slows one) is the exact "which failures mean what" reasoning they said they're grading.

6. Offload every blocking parser — Pillow, pypdf, video metadata — through `asyncio.to_thread(...)`. Call them directly and you freeze the event loop, which silently collapses your concurrency to one. This is the confirmed-by-every-source trap.

**The asyncio pitfall that matters most**

Because asyncio is single-threaded, your visited set needs no lock — but only if you never `await` between checking and adding. Keep check-and-add synchronous:

```python
# CORRECT — no await between the check and the add
if norm_url not in visited:
    visited.add(norm_url)
    await frontier.put((norm_url, depth + 1))   # await is fine AFTER the add
```

If you `await` between the `not in` check and the `.add()`, another coroutine can slip in and enqueue the same URL — you've reintroduced the double-fetch bug that asyncio was supposed to save you from. This is the subtle reason asyncio is the right call here (no locks, no thread-safety ceremony) and the one place it can still bite you. Worth a one-line comment in the code; reviewers who "read every line" look for exactly this.

Two smaller ones: match every `queue.get()` with a `queue.task_done()` or `queue.join()` hangs forever; and accumulate manifest records in memory, writing the JSON once at the end rather than rewriting the file per download.

**What we deliberately left out (README material)**

In-memory state only — no database. Manifest to a single JSON. No token bucket, no Redis, no Scrapy. Every one of those is a sentence in the "what I'd add with more time" section, framed as a deliberate choice, not an omission.

Want to go one level deeper on any single module — most likely `fetcher.py` (the retry state machine) or `urls.py` (normalization edge cases) — or start writing the mock API so we have something to run against?

### Human

At this moment we have a good framing of what we need to do at this project and our bounds.
Please write:

summery of our findings and implementaion plan & testing
the best practice we found on web and what should we adopt and use
comprehensive prompt for claude code that would help me to make a plan of how to implement this project - I need to write at first a plan of roadmap and than to deep dive and making a plan for each section on that roadmap
file with the demands we classify - must, Expected-but-unstated (senior baseline), nice to have
CLAUDE.MD - add into this file the prinicaiples - SOLID, DRY, YANGI, Readabilty is the most important, seperate the works to subagents - different agents should write the tests and the code and the tests should be writen first. do not commit without permission and before running code reivew sub agent - you should use your skill and delegate the code review task to gemini or antigravity. If you delegates subagent enforce them to use ReAct principle

### Assistant

We've got a clean, well-scoped picture. Let me write all five as files you can drop straight into the repo. Since these are markdown deliverables (no special skill needed for plain .md), I'll build them directly.

All five files are ready.

- `FINDINGS_AND_PLAN.md` — the full picture: assignment in plain terms, the 7 resolved ambiguities, architecture, the 5 decisions that carry the project, the phased build order, and the proportionate testing plan.
- `BEST_PRACTICES.md` — what the research confirmed, the 3 idioms to lift (header-first capped backoff, jitter-with-a-reason, `queue.join()` shutdown), the unanimous retry rules, and an adopt/skip table.
- `CLAUDE_CODE_PROMPT.md` — the two-phase prompt: Phase 1 produces a one-page roadmap and stops for your approval; Phase 2 deep-dives each section one at a time. It loads the other four files as authoritative and forbids writing code during planning.
- `REQUIREMENTS.md` — Must / Expected-but-unstated / Nice-to-have, with core-vs-peripheral tags and the effort-allocation table.
- `CLAUDE.md` — the principles you specified: readability-first, SOLID/DRY/YAGNI, tests-first TDD, separate test-author vs implementer subagents, no commit without permission, mandatory external code review (Gemini/Antigravity) before committing, and ReAct enforced on every subagent.

One thing worth calling out about how these fit together: `CLAUDE.md` and `REQUIREMENTS.md` are the two the Claude Code prompt leans on hardest — `CLAUDE.md` governs how it works, `REQUIREMENTS.md` governs what's in scope. Keep both honest and the YAGNI discipline mostly enforces itself.

When you're ready, the natural next step is to run the Phase 1 prompt and review the roadmap it produces — or, if you'd rather, we can sketch the roadmap here first so you walk into Claude Code already knowing what "good" looks like.

A few English notes, since you asked me to flag them:

- "summery" → "summary." Easy one to remember by meaning: summery is the adjective for summer weather ("a summery dress"); summary is the noun/condensed account you wanted. Different words, not just a typo.
- "seperate" → "separate." Extremely common misspelling. The trick that fixes it for good: there's "a rat" hiding in sep‑a‑ra‑te. The middle vowel is an a, not an e.
- "Readabilty" → "Readability." Missing an i: read‑abil‑i‑ty. The root is ability, which keeps its own i when you build the longer word.
- "YANGI" → "YAGNI." Third time on this one, so a memory hook: the letters spell the sentence You Aren't Gonna Need It — A‑G‑N‑I, in that order. "YANGI" swaps the N and G.
- And pure typos, no explanation needed: implementaion → implementation, prinicaiples → principles, reivew → review. Also "If you delegates subagent" → "if you delegate subagents" (drop the -s on the verb after you, add it to the plural noun).

Attachments produced in this turn (Claude.ai "Document" artifacts, not inlined by the share page):
- Findings and plan (`FINDINGS_AND_PLAN.md`)
- Best practices (`BEST_PRACTICES.md`)
- Claude code prompt (`CLAUDE_CODE_PROMPT.md`)
- Requirements (`REQUIREMENTS.md`)
- Claude (`CLAUDE.md`)
