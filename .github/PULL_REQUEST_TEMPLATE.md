## Summary
<!-- Brief description of what this PR does and why. -->

## Phase & Acceptance Criteria
- **Phase:** <!-- e.g. A2 – Canonical Fill Mapping -->
- **Acceptance Criteria Met:**
  - [ ] <!-- List each acceptance criterion from the phase definition -->

## Testing / Verification
- [ ] `pytest -q` passes
- [ ] Manual verification steps (if any): <!-- describe -->

## Architect Checkpoint
<!-- All items must be checked before merge. -->
- [ ] **Boundary cleanliness** — Changes respect layer boundaries (`core_os/` vs `domain/` vs `adapters/` vs `scripts/`)
- [ ] **No accidental coupling** — No new cross-domain imports or hidden dependencies introduced
- [ ] **Invariant enforcement** — Determinism, fail-closed behavior, and idempotency preserved
- [ ] **Acceptance criteria verified** — Phase acceptance criteria are satisfied and tested
- [ ] **Blast radius & rollback** — Impact is scoped; rollback path is clear
- [ ] **Next-phase readiness** — No loose ends that block the next phase

## Files Changed
<!-- List the key files modified and why (one line each) -->

## Phase Definition Reference
<!-- Phase: [ID] — see context/project_status.md for full scope and AC -->
