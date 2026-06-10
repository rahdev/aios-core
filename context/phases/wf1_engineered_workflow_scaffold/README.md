# Phase WF1 – Engineered Workflow Scaffold

## Objective

Establish a durable, engineer-controlled scaffolding system for all future phases: a system
context document, phase templates, a phase scaffold CLI, and an updated PR template.

## Scope

- `context/ARCHITECT_CONTEXT.md` — single-page layer map, data flow, and model invariant reference
- `context/templates/PHASE_CHAT_KICKOFF_TEMPLATE.md` — copy-paste session kickoff header with placeholders
- `context/templates/PHASE_CHECKLIST.md` — pre/during/end-of-phase checklist
- `scripts/scaffold_phase.py` — stdlib-only CLI; creates `context/phases/<id>_<slug>/` with README, DECISIONS, NOTES, TEST_PLAN
- `.github/PULL_REQUEST_TEMPLATE.md` — appended Files Changed and Phase Definition Reference sections
- `.claude/commands/prime.md` — updated reading list to include `context/ARCHITECT_CONTEXT.md`

## Out of scope

- Domain logic (`domain/`, `adapters/`, `core_os/`, schemas)
- New Python package dependencies
- A-track phase logic or test changes

## Acceptance criteria

- [x] `context/ARCHITECT_CONTEXT.md` created; accurately reflects layer boundaries, data flow, and model invariants
- [x] `context/templates/PHASE_CHAT_KICKOFF_TEMPLATE.md` created with clear placeholders and correct file references
- [x] `context/templates/PHASE_CHECKLIST.md` created with Before / During / End sections
- [x] `scripts/scaffold_phase.py` creates 4 template files; guards against overwrite without `--force`; exit 1 on conflict
- [x] `.github/PULL_REQUEST_TEMPLATE.md` retains all original sections with two new sections appended
- [x] `.claude/commands/prime.md` includes `context/ARCHITECT_CONTEXT.md` in reading list
- [x] No domain logic, adapter code, or test logic modified

## Deliverables

- `context/ARCHITECT_CONTEXT.md` (created)
- `context/templates/PHASE_CHAT_KICKOFF_TEMPLATE.md` (created)
- `context/templates/PHASE_CHECKLIST.md` (created)
- `scripts/scaffold_phase.py` (created)
- `.github/PULL_REQUEST_TEMPLATE.md` (2 sections appended)
- `.claude/commands/prime.md` (reading list updated)

## Result

All WF1 deliverables complete. Engineer-controlled workflow scaffold is operational. Phase WF1
is stable; no domain/adapter invariants were modified.
