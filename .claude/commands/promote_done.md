# /promote_done — Finalize a promotion after GitHub merge

Run immediately after merging a promotion PR on GitHub (integration → develop).

## Steps

### 1. Switch to develop and pull

```
git checkout develop
git pull
```

### 2. Run tests

```
source .venv/bin/activate && pytest -q
```

If any tests fail, stop immediately and print the failure output.

### 3. Report

Print:
```
develop is up to date and tests pass.
Promotion finalized.
```
