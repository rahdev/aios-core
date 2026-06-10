# WF11 — WF Cleanup Bundle

## Objective

Ship three small WF-track improvements in one branch:
1. Rewrite `/daily_update` slash command to use `run_daily_update.py` (Schwab auto-path + CSV fallback)
2. Add per-step timestamps to `run_phase.py`
3. Update `context/project_status.md` backlog (JSON sidecars, WF11/WF12 renumber)

## Scope

**In:**
- `.claude/commands/daily_update.md`
- `scripts/run_phase.py`
- `context/project_status.md`

**Out (WF-track invariant):**
- No changes to `domain/`, `adapters/`, `core_os/`, `schemas/`
- No new tests required

## Acceptance Criteria

- [ ] `/daily_update` with `SCHWAB_CLIENT_ID` set calls `run_daily_update.py` with no `--csv` flag
- [ ] `/daily_update` with `SCHWAB_CLIENT_ID` unset and CSV present calls `run_daily_update.py --csv data/input/raw_export.csv`
- [ ] `/daily_update` with `SCHWAB_CLIENT_ID` unset and no CSV present stops with clear error + remediation steps
- [ ] `run_phase.py` logs `=== <stage> === [started HH:MM:SS]` and `=== <stage> DONE === [elapsed Xm Ys]` for each stage
- [ ] `project_status.md` backlog includes weekly and monthly JSON sidecar items
- [ ] `project_status.md` renames WF11 launchd → WF12; adds WF11 heading for this phase
- [ ] `pytest -q` passes (251 tests)
