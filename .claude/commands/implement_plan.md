# commands/implement_plan.md

Implement the previously approved plan with minimal diffs.

Requirements:
- Only modify files listed in the approved plan. If any additional files require changes, stop and report the deviation before proceeding.
- Do not expand scope beyond the approved plan. If scope drift is detected, report it explicitly.
- Apply patches/diffs to the exact files planned
- Add/modify tests so changes are enforced
- Run tests (pytest -q) and report results
- Ensure:
  - schema validation remains strict
  - fail-closed behavior remains
  - audit events are appended
  - replay still works for deterministic paths
  - kill switch behavior unchanged

## Commit step (after tests pass)

1. Run `git restore .claude/settings.json` to drop session-only Bash entries.
2. Run `git status --short` and verify only files listed in the approved plan appear.
   - If any unplanned files are modified or untracked, **stop immediately** and report them.
     Do not commit until the deviation is resolved.
3. Stage only the planned files (never `git add .`):
   ```
   git add <file1> <file2> ...
   ```
4. Commit with a conventional message derived from the phase and change:
   ```
   git commit -m "<type>: <description> (<PHASE_ID>)"
   ```

Output:
- Summary of files changed
- pytest result
- Commit hash and message
- Any follow-up notes (edge cases)
