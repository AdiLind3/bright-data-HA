# Prompt for Claude Code — Two-Phase Planning

Paste the block below into Claude Code. It first produces a **roadmap**, then — only after
you approve it — deep-dives each roadmap section into a detailed sub-plan. It does **not**
write implementation code during planning.

---

## Context files to load first

Before doing anything, read these files in the repo and treat them as authoritative:

- `CLAUDE.md` (repo root) — engineering principles & workflow (SOLID, DRY, YAGNI, TDD, subagent
  duties, no-commit-without-permission, mandatory external code review, ReAct, `PROGRESS.md`).
- `REQUIREMENTS.md` (repo root) — Must / Expected-but-unstated / Nice-to-have classification.
- `plans/FINDINGS_AND_PLAN.md` — resolved decisions, architecture, phased plan, testing plan.
- `plans/BEST_PRACTICES.md` — researched idioms to adopt and anti-patterns to avoid.
- The original assignment `plans/junior-mid_assignment.md`.

If anything in these files is ambiguous or conflicts, **stop and ask me** — do not guess.

---

## THE PROMPT (paste into Claude Code)

> You are planning a Python site-crawler take-home. **Do not write implementation code yet.**
> Follow `CLAUDE.md` at all times, including the ReAct principle for any subagent you spawn.
>
> **Guardrails for this whole session:**
> - This is a planning task. Output plans, not implementation. No files created except plan
>   documents I approve.
> - Honor YAGNI ruthlessly: nothing enters the plan unless `REQUIREMENTS.md` marks it Must or
>   senior-baseline. Everything else is explicitly labeled "future work (README only)."
> - Readability is the top design value. Prefer the simplest structure that satisfies the spec.
> - No commits, ever, without my explicit permission.
>
> ### Phase 1 — Roadmap (do this first, then STOP)
>
> Produce a **high-level roadmap** as `PLAN_ROADMAP.md`: an ordered list of the major
> workstreams needed to deliver this project, matching the phased plan in `FINDINGS_AND_PLAN.md`
> (scaffolding + mock → pure URL core → fetcher/retry → processors + content routing →
> orchestration → manifest/logging/CLI → deliverables). For **each** roadmap item give only:
> its goal (1 sentence), its dependencies (which items must precede it), the requirement IDs it
> satisfies (from `REQUIREMENTS.md`), and its rough effort weight. Keep it to one page.
> Then **stop and ask me to approve or adjust the roadmap** before going deeper.
>
> ### Phase 2 — Per-section deep dives (only after I approve the roadmap)
>
> For each approved roadmap item, in dependency order, produce a focused sub-plan
> (`PLAN_<section>.md`). Do **one section at a time** and pause for my go-ahead between them.
> Each sub-plan must contain:
> 1. **Scope** — exactly what this section builds and, explicitly, what it does *not* (YAGNI line).
> 2. **Interfaces** — the public functions/classes and their signatures (types in/out). Respect
>    Single Responsibility: name the one job of each.
> 3. **Test plan (TDD, tests first)** — the specific test cases to write *before* implementation,
>    with the edge cases they cover. Note which subagent (test-author) owns them.
> 4. **Key decisions & tradeoffs** — only the ones that actually matter for this section; cite
>    the relevant decision from `FINDINGS_AND_PLAN.md` / `BEST_PRACTICES.md`. Don't re-litigate
>    settled choices.
> 5. **Risks / traps** — the concrete failure modes (e.g., for orchestration: `await` between
>    visited check-and-add; unmatched `task_done()`; blocking parser on the event loop).
> 6. **Definition of done** — the checklist that makes this section reviewable.
>
> ### Subagent rules for Phase 2
>
> When a section is ready to implement (a later, separate session), delegate per `CLAUDE.md`:
> a **test-author** subagent writes failing tests first; a separate **implementer** subagent
> makes them pass without editing the tests; then a **code-review** subagent delegates the
> review to an external model (Gemini/Antigravity) via the available skill. Every subagent
> operates on ReAct (Reason → Act → Observe). Nothing is committed until the external review
> passes and I grant permission. In *this* planning session, just describe how each section
> will be delegated — don't spawn implementers yet.
>
> Begin with **Phase 1** now. Produce `PLAN_ROADMAP.md`, then stop for my approval.

---

## How to drive it

1. Run the prompt → review `PLAN_ROADMAP.md` → approve or tweak.
2. Approve section-by-section; keep each deep-dive focused (push back if a plan over-engineers).
3. Only after all sub-plans are approved do you move to implementation — in a fresh session,
   with the TDD + subagent + external-review workflow from `CLAUDE.md`.
