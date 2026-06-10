# Phase [PHASE_ID] – [PHASE_NAME]: Session Kickoff

<!-- Copy this template at the start of each new phase implementation session.
     Replace all [PLACEHOLDER] tokens before sharing with Claude. -->

---

## Read first (in order)

1. `CLAUDE.md` — operating rules and invariants
2. `context/core_principles.md` — north star and patterns
3. `context/project_status.md` — Phase [PHASE_ID] section (scope, AC, governance)
4. `context/ARCHITECT_CONTEXT.md` — layer map, data flow, model invariants

---

## Current state

- **Previous phase:** [PREV_PHASE_ID] – [PREV_PHASE_NAME] — status: Complete / In Progress
- **Branch:** `feature/phase-[phase_id_lower]-[slug]` (created from `develop`)
- **Tests:** `pytest -q` → [N] passed, 0 failed
- **Workbook:** `data/output/journal.xlsx` — [describe current state, e.g. "2470 fills, 1019 trades"]

---

## Phase scope (from project_status.md)

<!-- Paste the Phase [PHASE_ID] Scope block here verbatim -->

---

## This session's task

<!-- Describe the specific deliverable for this session.
     Be explicit: what files change, what behavior is added. -->

---

## Out of scope

<!-- List things explicitly NOT included in this session.
     This prevents scope drift. -->

- [Item 1 that is explicitly excluded]
- [Item 2 that is explicitly excluded]

---

## Acceptance criteria

<!-- Paste the AC from project_status.md Phase [PHASE_ID] section -->

- [ ] [AC 1]
- [ ] [AC 2]

---

## Definition of done

- [ ] Tests added/updated and passing (`pytest -q`)
- [ ] Schemas updated if I/O changed
- [ ] `context/project_status.md` phase marked Complete (if fully done)
- [ ] `context/ARCHITECT_CONTEXT.md` updated if data flow changed
- [ ] PR created with all Architect Checkpoint items checked
