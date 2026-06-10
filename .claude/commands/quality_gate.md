# commands/quality_gate.md

Before finishing a task, perform this quality gate:

1) Run:
   - pytest -v
   - type/lint checks if configured (e.g., mypy, ruff). If not configured, note "N/A" explicitly.
2) Verify no secrets:
   - ensure .env is not tracked
   - ensure artifacts/ is ignored and not tracked
3) Verify invariants:
   - kill switch check still early
   - inputs validated before AI step
   - outputs validated; invalid output → BLOCK
   - audit log includes step chain
   - replay script works on a saved day
4) Verify acceptance criteria:
   - confirm each acceptance criterion for the current phase (from project_status.md) is satisfied
   - if any criterion is not met, report it explicitly as incomplete
5) Provide:
   - a short “what changed and why”
   - how to rollback (git commit reference if applicable)
