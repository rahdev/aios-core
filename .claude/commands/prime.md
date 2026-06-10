# commands/prime.md

Goal: quickly “prime” Claude Code with this workspace.

Instructions for Claude Code:
1) Read these files (in order):
   - CLAUDE.md
   - context/core_principles.md
   - context/project_status.md
   - context/ARCHITECT_CONTEXT.md
2) Summarize in <= 12 bullets:
   - invariants you must not break
   - how to run tests
   - current architecture boundaries (advisory vs execution)
   - current phase and its scope/acceptance criteria
   - layer boundary rules (what can import what)
3) Ask for the current task **only if** it is not provided.
4) Output a short checklist you will follow for this session:
   - plan → implement → tests → verify invariants
