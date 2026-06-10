# Phase WF1 – Engineered Workflow Scaffold: Test Plan

## New / modified test files

None — WF1 is docs/scripts-only. `scripts/scaffold_phase.py` is a CLI utility that produces
markdown files; it contains no domain behaviour requiring pytest unit tests.

## Test cases

| Check | Command | Expected output |
|---|---|---|
| Scaffold creates 4 files | `python scripts/scaffold_phase.py --phase WF1 --name "Test"` | 4 `WRITE` lines printed; `context/phases/wf1_test/` created; exit 0 |
| Guard: conflict without `--force` | re-run same command (no `--force`) | `ERROR: .../wf1_test already exists. Use --force to overwrite.` printed to stderr; exit 1 |
| Force overwrite | add `--force` flag | 4 `WRITE` lines printed; files overwritten; exit 0 |
| Domain tests unaffected | `source .venv/bin/activate && pytest -q` | `144 passed` |

## Edge cases and regressions

- [x] Scaffold target dir already exists without `--force` → exit 1, no partial writes, no files modified
- [x] Scaffold with `--force` overwrites all 4 files cleanly
- [x] No domain, adapter, or test file was modified (confirmed by `git diff --name-only`)
- [x] `pytest -q` baseline count unchanged at 144 after WF1 implementation
