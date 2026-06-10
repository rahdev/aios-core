# Phase WF1 – Engineered Workflow Scaffold: Architectural Decisions

Record significant architectural decisions and their rationale here.
Promote notes from NOTES.md to this file when a decision is stable.

---

<!-- Template for each entry:

## Decision [N] – [Short Title]
**Date:** YYYY-MM-DD
**Context:** Why this decision needed to be made.
**Options considered:** What alternatives were evaluated.
**Decision:** What was chosen.
**Rationale:** Why this option was selected.
**Consequences:** What changes or constraints follow from this decision.

-->

## Decision 1 – WF Track is Docs/Scripts-Only Governance

**Date:** 2026-03-02

**Context:** The project needed a way to improve engineer workflow (context docs, templates,
scaffold script) without violating the Execution Rule that blocks governance expansion on
the A-track roadmap.

**Options considered:**
- Add governance work directly as A-track tasks (rejected: mixes concerns, creates A-track dependencies)
- Skip governance docs until A-track is done (rejected: increases cognitive load on agents)
- Create a parallel WF track with explicit docs/scripts-only constraint (chosen)

**Decision:** WF-track phases are permitted if they are docs/scripts-only and do not modify
domain logic, adapter code, invariants, or schemas. WF phases run in parallel with the A-track
without blocking or disrupting A-track progression.

**Rationale:** Keeps A-track clean and unblocked. Governance improvements are low-risk and
additive. The constraint (no domain/adapter changes) is enforceable and auditable.

**Consequences:** `context/project_status.md` Execution Rule updated with a narrow WF exception.
Future WF phases must satisfy the same docs/scripts-only constraint.
