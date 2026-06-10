# /promote — Promote integration → develop

Creates a promotion PR from `integration` to `develop`. Run this after a
feature PR has been merged into `integration`.

No flags.

---

## Steps

### 1. Switch to integration, pull, and run tests

```
git checkout integration
git pull
source .venv/bin/activate
pytest -q
```

If any tests fail, **stop immediately** and print the failure output.
Do not create the promotion PR until tests pass on the pulled integration branch.

### 2. Check for commits to promote

```
git log origin/develop..origin/integration --oneline
```

If there are no commits to promote, **stop immediately**:
```
integration and develop are already in sync. Nothing to promote.
```

### 3. Build PR body

Summarize the commits being promoted:
- List each commit (hash + message)
- Note files changed (from `git diff origin/develop...origin/integration --name-only`)
- State: no code changes if only `.claude/`, `context/`, or `career/` files changed

### 4. Create promotion PR

```
gh pr create \
  --base develop \
  --head integration \
  --title "chore: promote integration -> develop (<brief summary>)" \
  --body-file /tmp/pr_promote_body.md
```

Write the body to `/tmp/pr_promote_body.md` first, then run the command.

### 5. Delete the feature branch

Determine the feature branch that was just promoted (from the commits in step 2 — look for the merge commit referencing a `feature/phase-*` branch, or ask the user if ambiguous).

Delete it locally and attempt remote deletion (fail-open if already deleted on GitHub):

```
git branch -d feature/<branch-slug>
git push origin --delete feature/<branch-slug> 2>/dev/null || echo "Remote branch already deleted — skipping."
```

### 6. Print PR URL and confirm

Print the PR URL and confirm:
```
Promotion PR created: <URL>
Merge on GitHub when ready.

After merging on GitHub:
[ ] git checkout develop && git pull
[ ] source .venv/bin/activate && pytest -q
```
