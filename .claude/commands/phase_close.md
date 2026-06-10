# /phase_close — Automated phase closeout

Runs the full closeout sequence for the current phase: tests, career docs,
COMPLETE heading, AC checkboxes, PR artifacts. After this command, the only
remaining human action is reviewing `artifacts/pr_prepare/pr_draft.md` and
running the printed `gh pr create` command.

---

## Steps

### 1. Determine phase ID (FAIL-CLOSED)

Use the same logic as `/pr`:
- Run `git branch --show-current`
- Extract phase ID from `feature/phase-<id>-<slug>`
- If not on a feature branch, **stop immediately**:
  ```
  Error: /phase_close must be run on a feature branch (feature/phase-<ID>-<slug>).
  Current branch: <branch>
  ```

### 2. Check for uncommitted changes (FAIL-CLOSED)

Run:
```
git status --short
```

If there are any modified tracked files or untracked non-gitignored files, **stop immediately**:

```
Error: Working tree is not clean. Commit or discard all changes before running /phase_close.

Uncommitted / untracked files:
  <list each file from git status --short>

All implementation changes must be committed before closeout begins.
Commit them, then re-run /phase_close.
```

Do not proceed until `git status --short` returns no output.

### 3. Run tests

```
source .venv/bin/activate && pytest -q
```

If any tests fail, **stop immediately** and print the failure output.
Do not proceed until tests pass.

### 4. Generate and commit career docs

Read the following to understand what this phase delivered:
- `context/project_status.md` — phase section (objective, scope, AC)
- `git diff integration...HEAD` — actual code/doc changes

Then update all 5 career files. Each update must reflect the actual phase work:

**`career/case_study_log.md`**
Add a new phase entry with sections:
- Problem / Risk
- Design Decision
- Outcome
- Skills Demonstrated (include "Claude Code custom slash commands" if any `.claude/commands/` files were added or modified)

**`career/resume.md`**
Add a phase section under the appropriate track. If any `.claude/commands/` files
were added or modified, include "Custom Claude Code slash commands" as a deliverable bullet.

**`career/resume_executive.md`**
Add phase to Delivered Phases section.

**`career/client_proposal.md`**
Add phase to Proof Points section.

**`career/client_proposal_executive.md`**
Add phase to Delivered Results section.

After all 5 files are updated:
```
git add career/
git commit -m "docs: career docs for <PHASE_ID>"
```

### 5. Mark phase COMPLETE

In `context/project_status.md`, change the phase heading from `(IN PROGRESS)` to `(COMPLETE)`.

```
git add context/project_status.md
git commit -m "chore: mark <PHASE_ID> COMPLETE"
```

### 6. Run /pr --no-tests

This applies remaining objective AC checkboxes, generates `artifacts/pr_prepare/pr_draft.md`,
and prints the `gh pr create` command.

(`--apply-status` is now the default — no extra flag needed.)

After `/pr` completes, commit any changes it made to `context/project_status.md`:

```
git add context/project_status.md
git commit -m "chore: apply <PHASE_ID> objective AC checkboxes"
```

If `project_status.md` was not modified (no objective ACs were auto-applied), skip this commit.

### 7. Push branch to remote

```
git push -u origin <current-branch>
```

This is required before `gh pr create` can be run. Push is automated here because it is
a mechanical prerequisite with no decision needed.

### 8. Print closeout summary

```
Phase <PHASE_ID> closeout complete:
[x] pytest -q passed
[x] Career docs committed
[x] (COMPLETE) heading committed
[x] AC checkboxes applied and committed
[x] pr_draft.md generated at artifacts/pr_prepare/pr_draft.md
[x] Branch pushed to remote

Remaining (human):
[ ] Review artifacts/pr_prepare/pr_draft.md
[ ] Run the printed gh pr create command
[ ] Merge the PR on GitHub
[ ] Run /promote to create the integration → develop promotion PR
```
