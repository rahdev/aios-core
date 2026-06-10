# /pr — Validate, generate, and open a pull request

Runs governance validation, generates a PR description grounded in the actual
diff, writes `artifacts/pr_prepare/pr_draft.md`, and prints (does not run)
the `gh pr create` command for your review.

Accepted flags (pass after `/pr`):
- `--no-tests`        — skip pytest when running the validator
- `--no-apply-status` — skip applying objective AC checkbox edits to project_status.md
                        (apply-status runs by default; heading COMPLETE is NEVER applied automatically)

---

## Steps

### 1. Determine phase ID (FAIL-CLOSED)

- If the first argument matches `WF\d+` or `A\d+` (case-insensitive), use it
  directly (uppercase it).
- Otherwise run:
  ```
  git branch --show-current
  ```
  Extract phase ID from `feature/phase-<id>-<slug>`:
  - `feature/phase-wf2-pr-prep` → `WF2`
  - `feature/phase-a4-dashboard` → `A4`
- If the phase ID cannot be determined from either source, **stop immediately**
  with a clear message. Do not proceed to validation or PR generation.

### 2. Run validation script

Assemble the command:
```
python scripts/pr_prepare.py --phase <PHASE_ID> --base integration --check-template
```
Append `--no-tests` if the user passed it.
Append `--apply-status` unless the user passed `--no-apply-status`.

Run the command. If it exits non-zero, **stop immediately** — print the full
stdout and stderr. Do not proceed to PR generation.

### 3. Read inputs

Read each of the following:
- `artifacts/pr_prepare/pr_title.txt`
- `artifacts/pr_prepare/validation_report.md`
- `artifacts/pr_prepare/proposed_status_patch.diff`
- `.github/PULL_REQUEST_TEMPLATE.md`          (structure — do NOT modify this file)
- `context/project_status.md`                 (locate phase section: objective, scope, AC)
- Run `git diff integration...HEAD`           (full diff — primary source of truth for content)

### 4. Generate PR body

Preserve `.github/PULL_REQUEST_TEMPLATE.md` headings verbatim and in order.
Fill each section based on the diff and phase definition:

**## Summary**
2–4 sentences: what changed, why it was needed, what it delivers.
Base this on the actual code changes in the diff, not path names or phase title alone.

**## Phase & Acceptance Criteria**
- Phase: paste the heading line verbatim from `context/project_status.md`
- For each AC item, apply this decision rule strictly:
  - Mark `[x]` if the AC can be confirmed by reading the diff — code was
    added, deleted, renamed, or a test was updated to assert the new behavior.
    Do NOT add a `Note:` sentence after a `[x]` item.
  - Mark `[ ]` ONLY for ACs that require a live pipeline run, manual workbook
    inspection, or human judgment that CANNOT be determined from static diff
    analysis (e.g. "output is deterministic across runs", "exits non-zero on
    all failure conditions", "dashboard renders correctly").
    For `[ ]` items, add one `Note:` sentence describing what manual step
    would confirm it.
  - **Never leave `[ ]` on an AC that the diff already proves.** If you find
    yourself writing "Note: confirmed from diff" after a `[ ]`, that is a bug —
    flip it to `[x]` and remove the Note.

**## Testing / Verification**
- pytest result from `validation_report.md` (PASSED / SKIPPED / FAILED)
- Manual verification steps specific to the changes in this PR

**## Architect Checkpoint**
Preserve the checklist verbatim from `.github/PULL_REQUEST_TEMPLATE.md`.
Do NOT pre-check any items — these are for the human reviewer.

**## Files Changed**
For each file in the diff: write one accurate line describing what actually
changed in that file. Base it on the diff content, not path-based heuristics.
Sort alphabetically.

**## Phase Definition Reference**
`Phase <PHASE_ID> — see context/project_status.md for full scope and AC`

Constraints:
- No timestamps, no randomness — same diff state must produce the same body.
- Cap any embedded log snippets at 2000 characters.
- Do not modify `.github/PULL_REQUEST_TEMPLATE.md`.

### 5. Write artifacts/pr_prepare/pr_draft.md

Write the complete generated PR body to `artifacts/pr_prepare/pr_draft.md`.
Overwrite if the file already exists.

### 6. Show governance update

Read `artifacts/pr_prepare/proposed_status_patch.diff`.

- If the file contains only `# No changes proposed` or is empty:
  Print: `No project_status.md changes proposed.`

- If the diff has content AND `--no-apply-status` WAS passed:
  Print the full diff, labeled:
  ```
  Proposed changes to context/project_status.md (not applied — --no-apply-status was set).
  Re-run /pr without --no-apply-status to apply objective AC checkbox edits.
  Note: heading (COMPLETE) is never applied automatically — verify remaining ACs manually.
  ```

- If the diff has content AND `--no-apply-status` was NOT passed (default):
  Print the full diff, labeled:
  ```
  Applied objective AC checkbox edits to context/project_status.md.
  Heading (COMPLETE) was NOT applied — verify remaining ACs manually, then update the heading.
  ```

### 7. Print gh pr create command (do NOT run it)

Print exactly the following (substitute the branch name from `git branch --show-current`):

```
gh pr create \
  --base integration \
  --head <current-branch> \
  --title "$(cat artifacts/pr_prepare/pr_title.txt)" \
  --body-file artifacts/pr_prepare/pr_draft.md
```

Do not execute this command. The human reviews `pr_draft.md` and runs the
command when ready.

After running `gh pr create`, print this reminder:

```
Next steps:
1. Open the PR on GitHub
2. In the Reviewers panel (right side), click "Request review from Copilot"
3. Wait ~1 minute for Copilot to post its review
4. Bring the review back to Claude to verify before applying any fixes
5. Merge when review items are resolved
```
