# WF29 — Journal Integrity Check

## Context

A11 migrated journal.xlsx fills and trades to SQLite (bars.db) with dual-write during
a 2-week verification period. During this period we need a daily automated check that
confirms SQLite data matches xlsx, pipeline errors are absent, and manual fields are
preserved — with a Telegram report delivered daily after the pipeline runs.

**WF-track phase.** No changes to `domain/`, `adapters/`, `core_os/`, or `schemas/`.

---

## What to Build

### 1. `scripts/journal_integrity_check.py` — New integrity check script

Runs daily after the daily pipeline. Performs these checks and sends a Telegram report.

**Checks:**

1. **Fill count** — query SQLite `fills` table total + today's count; read fills_clean sheet
   from xlsx and compare totals. Flag if SQLite total < xlsx total (missing fills).

2. **Trade count** — query SQLite `trades` table total + today's count; read trades_derived
   sheet from xlsx and compare totals. Flag if mismatch.

3. **Pipeline error scan** — scan the most recent daily pipeline log
   (`artifacts/logs/daily_pipeline_*.log` — pick most recent by mtime) for the string
   `WARNING: export_trades_to_db failed`. Report count of matches (0 = clean).

4. **Manual fields check** — query SQLite `trades` where `execution_quality IS NOT NULL OR
   mistake_tag IS NOT NULL`; count rows. Compare against xlsx trades_derived rows with
   non-empty execution_quality or mistake_tag. Flag if SQLite count < xlsx count (wiped fields).

5. **P&L delta** — call `_compute_summary()` from `trade_export.py` using SQLite trades;
   read net_pnl from xlsx dashboard tab cell (or recompute from trades_derived sheet).
   Report delta. Flag if |delta| > $0.01.

**Telegram report format:**
```
✅ Journal Integrity: YYYY-MM-DD
Fills  — SQLite: N,NNN  xlsx: N,NNN  delta: 0  [⚠️ if delta != 0]
Trades — SQLite: N,NNN  xlsx: N,NNN  delta: 0  [⚠️ if delta != 0]
Manual fields: N/N intact
Pipeline errors: None  [or: N WARNING(s) found]
Net P&L — get_summary: $X.XX  xlsx dashboard: $X.XX  delta: $0.00  [⚠️ if |delta| > $0.01]

Overall: ✅ Clean  [or: ⚠️ N issue(s) found]
```

The fill count, trade count, and P&L comparisons confirm that bars.db contains the same
data as journal.xlsx and that get_summary produces the same metrics as the xlsx dashboard tab.

If any check flags an issue, the overall line uses ⚠️ and lists each issue.
Telegram send uses `fail-open` pattern (never raises; logs error if Telegram fails).

Script accepts optional `--date YYYY-MM-DD` flag (defaults to today).

**Imports to use:**
- `core_os.db.engine.SessionLocal` + `core_os.db.models.FillRecord, TradeRecord` for SQLite queries
- `adapters.broker.tos.trade_export._compute_summary` for P&L recomputation (get_summary path)
- `core_os.utils.telegram.send_telegram_message` for Telegram delivery
- `pandas` for xlsx reads
- Standard `_log(msg, error=False)` helper with HH:MM:SS prefix

**Journal path:** `data/output/journal.xlsx` (read-only; configurable via `--journal` flag,
default `data/output/journal.xlsx`).

**xlsx fill count source:** row count of fills_clean sheet (excluding header).
**xlsx trade count source:** row count of trades_derived sheet (excluding header).
**xlsx P&L source:** sum of net_pnl column from trades_derived sheet.
**get_summary P&L source:** call `_compute_summary()` with all SQLite trades and return net_pnl field.

### 2. `config/launchd/com.raheem.agentos.journal_integrity_check.plist.template`

Runs on Mac Mini. Fires at 1:45 PM PST weekdays Mon–Fri (after daily pipeline at 1:15 PM).

Placeholders:
- `__VENV_PYTHON__` — Mac Mini venv Python path
- `__REPO_ROOT__` — Mac Mini repo path

Schedule: Hour=13, Minute=45, Weekday 1–5.

Log to:
- `__REPO_ROOT__/artifacts/logs/journal_integrity_check_launchd.log`
- `__REPO_ROOT__/artifacts/logs/journal_integrity_check_launchd.error.log`

`RunAtLoad` = false.

### 3. `context/project_status.md` — Add WF29 phase section + mark COMPLETE

Add WF29 to the WF-track phases section. Also update the backlog:
- Strike A8, A9, A10, A11 from the sequenced A-track list (all COMPLETE)
- Update "next up" to A12

### 4. All 5 career docs — Add WF29 entry

- `career/case_study_log.md`
- `career/resume.md`
- `career/resume_executive.md`
- `career/client_proposal.md`
- `career/client_proposal_executive.md`

---

## Files to Create / Modify

- `scripts/journal_integrity_check.py` — **new**
- `config/launchd/com.raheem.agentos.journal_integrity_check.plist.template` — **new**
- `context/project_status.md` — WF29 phase section + backlog update
- `career/case_study_log.md` — WF29 entry
- `career/resume.md` — WF29 entry
- `career/resume_executive.md` — WF29 entry
- `career/client_proposal.md` — WF29 entry
- `career/client_proposal_executive.md` — WF29 entry

---

## Acceptance Criteria

- [ ] `scripts/journal_integrity_check.py` exists; performs all 5 checks
- [ ] Telegram report sent on success and on any flagged issue
- [ ] Fail-open Telegram (script never raises on Telegram failure)
- [ ] `--date` flag accepted; defaults to today
- [ ] `config/launchd/com.raheem.agentos.journal_integrity_check.plist.template` exists
- [ ] Schedule is 1:45 PM (Hour=13, Minute=45) Mon–Fri
- [ ] `pytest -q` passes
- [ ] Career docs updated (all 5 files)
- [ ] Phase marked COMPLETE in `context/project_status.md`
- [ ] Backlog updated: A8–A11 struck, A12 marked next

---

## Verification

```bash
pytest -q
python scripts/journal_integrity_check.py --date 2026-05-01
# Confirm Telegram message received
```

---

## Autonomous Execution Sequence

1. `git checkout develop && git pull && git checkout -b feature/phase-wf29-journal-integrity-check`
2. Write NOTES.md spec (this file) on branch
3. `python scripts/run_phase.py --phase WF29 --spec-file context/phases/wf29_journal_integrity_check/NOTES.md`
4. Agent: creates script + plist, career docs, marks COMPLETE, /pr, pushes, gh pr create
5. **Human:** review PR on GitHub, merge
6. `/promote`
7. **Human:** merge promotion PR
8. `/promote_done`
9. **Human (Mini):** git pull, copy + edit plist template, launchctl load
