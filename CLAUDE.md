# CLAUDE.md — Engineering Principles & Workflow

This file governs how Claude Code works in this repository. Read it before every task and
follow it without exception. When a rule here conflicts with a request, **stop and ask.**

---

## 1. Engineering principles (in priority order)

**Readability is the highest priority.** If a clever solution and a readable one disagree,
choose readable. Code is read far more often than written, and every line here will be read
in a code review. Prefer clear names, small functions, obvious control flow, and comments
that explain *why* (not *what*).

- **SOLID** — especially **S**ingle Responsibility (each module/function does one thing;
  `urls.py` normalizes, `fetcher.py` fetches+retries, `processors.py` extracts — never mixed)
  and **D**ependency Inversion (depend on the `fetch_url` interface, not a concrete client, so
  the mock and the real endpoint are swappable).
- **DRY** — one source of truth per concept. URL normalization lives in **one** function
  called everywhere; the status→decision map lives in **one** place. No copy-pasted logic.
- **YAGNI** — build only what the requirements need. No database, no token bucket, no Redis,
  no config framework, no abstraction "for later." If it's not in `REQUIREMENTS.md` under
  Must or the senior baseline, it goes in the README's future-work section, not the code.

**Tie-breaker:** Readability > SOLID/DRY structure > cleverness. Never sacrifice clarity for
a premature abstraction.

---

## 2. Test-Driven Development — tests first, always

**Tests are written before the implementation.** For every unit of graded logic (URL
normalization, domain matching, retry classification, content-type routing):

1. Write the failing test first, capturing the intended behavior and edge cases.
2. Only then write the minimum implementation to pass it.
3. Refactor for readability with tests green.

No implementation of core logic is committed without a test that was written first.

---

## 3. Subagent separation of duties

Work is delegated to **separate subagents with distinct roles** — the agent that writes
tests is **not** the agent that writes the implementation. This preserves independence:

- **Test-author subagent** — writes the failing tests from the spec/requirements. Does not
  see or write the implementation.
- **Implementer subagent** — makes the tests pass. Does not modify the tests to fit the code
  (if a test is wrong, it flags it back, it does not silently edit it).
- **Code-review subagent** — see §5.

**Every subagent must operate on the ReAct principle** (Reason → Act → Observe → repeat):
state its reasoning, take one concrete action, observe the result, and reason again before
the next action. No blind multi-step execution without observing intermediate results.
Enforce this explicitly in every subagent delegation.

---

## 4. No commits without permission

- **Never `git commit` without my explicit permission.** Stage and show me the diff; wait.
- Commit history is part of the graded submission — commits must be **small, logical, and
  message-clear** (one concern per commit).
- Never `git push` or force-push without explicit permission.

---

## 5. Mandatory code review before any commit

Before requesting permission to commit, the changes **must** pass a code-review subagent.

- Use the available **skill / tooling to delegate the code review to an external model —
  Gemini or Antigravity** — not the same agent that wrote the code. Independent eyes only.
- **Trigger it early and often, not just at commit time.** After each major change — or as
  soon as a function / class is finished — delegate the touched files to Gemini for review via
  the **`gemini-bridge` MCP server**, using the **`consult_gemini_with_files`** tool (pass the
  changed file paths plus a short intent describing what to check). Reviewing in small
  increments catches issues while the change is fresh and cheap to fix, rather than in one
  large pre-commit sweep.
- The review checks: correctness, readability, SOLID/DRY/YAGNI adherence, error handling,
  and the asyncio-specific traps (no `await` between visited check-and-add; blocking parsers
  offloaded via `asyncio.to_thread`; every `queue.get()` matched by `task_done()`).
- The review subagent also follows **ReAct**: reason about each finding, act (comment/flag),
  observe, continue.
- Surface the review findings to me. Only after findings are addressed do you ask to commit.

**Order of operations for any change:** tests-first → implement → external code review
(Gemini/Antigravity) → address findings → ask permission → commit → **update `PROGRESS.md`**
(see §7) at each transition so the current state and next step are always accurate.

---

## 6. Async & correctness guardrails (project-specific)

- Never call blocking IO (`requests`, `time.sleep`, Pillow, pypdf, ffprobe) directly inside a
  coroutine — use `aiohttp`/`httpx`, `asyncio.sleep`, and `asyncio.to_thread` for parsers.
- Keep the visited-set check-and-add **synchronous** — never `await` between `if url not in
  visited` and `visited.add(url)`.
- One `normalize()` function is the only dedup key. One status→decision map is the only retry
  policy. Match every `queue.get()` with `task_done()`.

---

## 7. Progress file — the living record of where we are

Keep a single dynamic progress file, **`PROGRESS.md`** at the repo root, updated **on the fly**
so that at any moment — a new session, a context reset, a fresh subagent — we can answer two
questions without re-reading the whole codebase: **what was just done** and **what comes next.**

- **It is dynamic.** Update it *as work happens*, not at the end. Rewrite the "Current state"
  and "Next step" each time they change; the file always reflects the present, not a diary you
  append to forever.
- **Keep it short and current.** It is a status board, not a log. Prune finished detail down to
  a one-line "Done" entry; the live detail lives under "In progress" and "Next".
- **It is not a commit substitute.** Git history is the permanent record; `PROGRESS.md` is the
  volatile "you are here" marker between commits and sessions.

**Required structure (keep these headings):**

```markdown
# PROGRESS — Web Crawler

_Last updated: <date/time> · Current phase: <Phase N — name from FINDINGS_AND_PLAN.md>_

## Current state (one paragraph)
Where we are right now, in plain language.

## Done
- [x] <completed unit> — <commit hash if committed, else "uncommitted">

## In progress
- [ ] <the one thing being worked on now> — <which step of the tests-first → implement →
      review → address → commit loop it is at>

## Next step
- The single next action to take. If blocked, state the blocker and the question to ask.

## Open questions / decisions pending
- Anything waiting on the user, or an ambiguity not yet resolved.
```

**When to update it (non-negotiable):**

- At the **start** of a work session — read it first to reload context.
- After each step of the §5 order of operations (a test written, an implementation passing,
  a review returned, a commit made).
- Before **ending** a session or handing off to a subagent — leave "Next step" accurate.
- Whenever a decision is made or an open question is resolved.

Subagents receive the relevant slice of `PROGRESS.md` in their brief and, on finishing, report
what to write back into it — the orchestrating agent updates the file (one source of truth).

---

## 8. When in doubt

Stop and ask. A short question now beats an unrequested abstraction, an unpermitted commit,
or a clever line no reviewer can follow.
