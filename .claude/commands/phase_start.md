# /phase_start — Start a new phase

Sets up everything needed to begin a phase: primes context, creates the branch
from develop, runs the scaffold, and adds a stub entry to project_status.md.

Accepted argument (required):
- `<PHASE_ID> <slug>` — phase ID and branch slug
  Example: `/phase_start A4 dashboard-activation`

---

## Steps

### 1. Validate arguments

If `<PHASE_ID>` or `<slug>` are missing, **stop immediately**:
```
Error: usage is /phase_start <PHASE_ID> <slug>
Example: /phase_start A4 dashboard-activation
```

### 2. Prime context (inline)

Read the following files:
- `CLAUDE.md`
- `context/project_status.md`
- `context/ARCHITECT_CONTEXT.md`

Summarize in ≤ 10 bullets:
- Non-negotiable invariants
- Branching policy
- Current phase landscape (COMPLETE / IN PROGRESS / PENDING)
- Layer boundary rules (what can import what)
- How to run tests

### 3. Switch to develop and pull

```
git checkout develop
git pull
```

If working tree is dirty, **stop immediately** and list uncommitted changes.

### 4. Create feature branch

```
git checkout -b feature/phase-<PHASE_ID>-<slug>
```

Lowercase the phase ID for the branch name (e.g., `A4` → `a4`).

### 5. Backlog cleanup (first commit on branch)

Scan `context/project_status.md` for any items in the `## Backlog` section that are now
clearly stale, superseded, or already landed (based on COMPLETE phases visible in the same
file). Also check the persistent memory index (`MEMORY.md`) for any backlog items that were
discussed but not yet written to `project_status.md`.

- If stale items are found OR un-captured backlog items exist: update `project_status.md`
  and commit with message `chore: backlog cleanup on phase-<PHASE_ID> branch`.
- If backlog is already clean and current, skip silently — no commit needed.

Do **not** close or remove items that are still pending; only update items where the current
state of `project_status.md` clearly shows they are done or superseded.

### 6. Run scaffold

```
python scripts/scaffold_phase.py --phase <PHASE_ID> --name "<slug>"
```

Print the output. If the script fails, stop and report the error.

### 6b. Capture spec (if provided)

Check for spec content in two places (in order):
1. The current message — any text after the `<PHASE_ID> <slug>` arguments
2. The immediately preceding user message in the conversation context

If spec content is found in either location:
- Write it verbatim to `context/phases/<id>_<slug>/NOTES.md`, replacing the scaffold template entirely
- Print: `Spec saved to context/phases/<id>_<slug>/NOTES.md`

If no spec content is found in either place, leave the scaffold template in NOTES.md unchanged and print nothing.

**Supported patterns:**

Pattern A — spec in same message (after args):
```
/phase_start WF7 daily-analysis

Phase Spec: WF — /daily_analysis Command
[full spec text here]
```

Pattern B — spec in prior message:
```
User:  Here is the spec for the next phase: [paste spec]
User:  /phase_start WF7 daily-analysis
```

In both patterns, the spec is written to `context/phases/wf7_daily_analysis/NOTES.md`.
The agent running `/phase_start` as part of `run_phase.py` passes no spec, so NOTES.md
already contains the spec written by the human's prior interactive `/phase_start` call.

### 6. Add stub entry to project_status.md (if not already present)

Check `context/project_status.md` for an existing `## Phase <PHASE_ID>` heading.

If NOT present, insert the following stub after the last `---` separator in the
appropriate track section (WF track or A-track):

```
## Phase <PHASE_ID> – <Slug Title> (IN PROGRESS)

Objective:
<!-- TODO: describe what this phase delivers -->

Scope:
<!-- TODO: list files/modules in scope -->

Out of Scope:
<!-- TODO: list explicit exclusions -->

Acceptance Criteria:
- [ ] [TODO: AC 1]
- [ ] [TODO: AC 2]

Verification:
<!-- TODO: commands to verify ACs -->

---
```

If already present, note it and skip insertion.

### 7. Load scaffold context (if populated)

Check for existing scaffold files at `context/phases/<id>_<slug>/`:
- `README.md`
- `DECISIONS.md`
- `NOTES.md`
- `TEST_PLAN.md`

For each file that exists and has meaningful content (not just template placeholders),
read it and include a brief summary in the prime output. If all files are empty or
only contain placeholder comments, skip silently — do not mention the scaffold at all.

### 8. Confirm and next steps

Print:
```
Phase <PHASE_ID> started:
[x] Context primed
[x] Branch created: feature/phase-<PHASE_ID>-<slug>
[x] Backlog cleanup committed (or already clean — skipped)
[x] Scaffold files written to context/phases/
[x] project_status.md stub added (or already existed)
[x] Scaffold context loaded (or empty — skipped)

Next (human):
[ ] Fill in objective, scope, and AC in context/project_status.md
[ ] Begin implementation
[ ] Run /phase_close when ready to close out
```
