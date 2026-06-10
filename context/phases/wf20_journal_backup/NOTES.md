# WF20 — Journal Backup via rsync

## Context

`data/journal.xlsx` is now the single source of truth on Mac Mini
(`~/agentos/core-agent-os/data/`). MacBook no longer has a live copy.
This phase adds a launchd job on MacBook that rsyncs the journal from
Mac Mini to MacBook daily at 1:30 PM PST (after market close and after
the daily pipeline has run at 1:15 PM).

**WF-track phase.** No changes to `domain/`, `adapters/`, `core_os/`,
or `schemas/`.

---

## What to Build

### 1. `scripts/journal_backup.py` — New backup script

Python wrapper that rsyncs `data/` from Mac Mini to MacBook and sends a
Telegram alert on success or failure. Mac Mini connection configured via
`.env`: `MACMINI_USER`, `MACMINI_HOST`, `MACMINI_REPO`.

- Success: sends "✅ Journal backup complete — data/ synced from Mac Mini"
- Failure: sends "🔴 Journal backup FAILED" with stderr output
- Fail-open Telegram (never raises)

### 2. `config/launchd/com.raheem.agentos.journal_backup.plist.template`

Runs on MacBook. Fires at 1:30 PM PST weekdays Mon–Fri.
Calls `scripts/journal_backup.py` via venv Python.

Placeholders:
- `__VENV_PYTHON__` — MacBook venv Python path
- `__REPO_ROOT__` — MacBook repo path

Mac Mini connection via `.env` (not hardcoded in plist).

Schedule: 1:30 PM (Hour=13, Minute=30) Mon–Fri (Weekday 1–5).

Log to:
- `__REPO_ROOT__/artifacts/logs/journal_backup_launchd.log`
- `__REPO_ROOT__/artifacts/logs/journal_backup_launchd.error.log`

`RunAtLoad` = false.

### 3. `.env.template` — Add MACMINI_* vars

Document `MACMINI_USER`, `MACMINI_HOST`, `MACMINI_REPO` in `.env.template`.

### 4. `context/project_status.md` — Add WF20 phase section + mark COMPLETE

Add WF20 to the WF-track phases section. Mark COMPLETE.

### 3. All 5 career docs — Add WF20 entry

- `career/case_study_log.md`
- `career/resume.md`
- `career/resume_executive.md`
- `career/client_proposal.md`
- `career/client_proposal_executive.md`

---

## Installation Instructions (for README comment in plist)

```
Replace __VENV_PYTHON__ and __REPO_ROOT__, add MACMINI_* to .env, then on MacBook:
  cp config/launchd/com.raheem.agentos.journal_backup.plist.template \
     ~/Library/LaunchAgents/com.raheem.agentos.journal_backup.plist
  launchctl load ~/Library/LaunchAgents/com.raheem.agentos.journal_backup.plist
```

---

## Files to Create / Modify

- `scripts/journal_backup.py` — **new** rsync wrapper with Telegram alerting
- `config/launchd/com.raheem.agentos.journal_backup.plist.template` — **new**
- `.env.template` — add MACMINI_USER, MACMINI_HOST, MACMINI_REPO vars
- `CLAUDE.md` — two-machine development model section
- `context/project_status.md` — WF20 phase section + COMPLETE
- `career/case_study_log.md` — WF20 entry
- `career/resume.md` — WF20 entry
- `career/resume_executive.md` — WF20 entry
- `career/client_proposal.md` — WF20 entry
- `career/client_proposal_executive.md` — WF20 entry

---

## Acceptance Criteria

- [ ] `scripts/journal_backup.py` exists; sends Telegram on success and failure
- [ ] `config/launchd/com.raheem.agentos.journal_backup.plist.template` exists with
      `__VENV_PYTHON__` and `__REPO_ROOT__` placeholders
- [ ] Schedule is 1:30 PM (Hour=13, Minute=30) Mon–Fri
- [ ] Mac Mini connection via `.env` (MACMINI_USER, MACMINI_HOST, MACMINI_REPO)
- [ ] Log paths use `__REPO_ROOT__/artifacts/logs/journal_backup_launchd.log`
- [ ] `pytest -q` passes
- [ ] Career docs updated (all 5 files)
- [ ] Phase marked COMPLETE in `context/project_status.md`

---

## Verification

```bash
pytest -q  # full suite must pass (no Python changes, so this is a sanity check)

# Manual install test (MacBook):
cp config/launchd/com.raheem.agentos.journal_backup.plist.template \
   /tmp/journal_backup_test.plist
# Edit placeholders in /tmp/journal_backup_test.plist
# Confirm rsync command is correct by inspection
```

---

## Autonomous Execution Sequence

1. `git checkout develop && git pull && git checkout -b feature/phase-wf20-journal-backup`
2. Write NOTES.md spec (this file) on branch
3. `python scripts/run_phase.py --phase WF20 --spec-file context/phases/wf20_journal_backup/NOTES.md`
4. Agent: creates plist template, career docs, marks COMPLETE, runs /pr, pushes, gh pr create
5. **Human:** review PR on GitHub, merge
6. `/promote`
7. **Human:** merge promotion PR
8. `/promote_done`
9. **Human (MacBook):** git pull develop, copy + edit plist template, launchctl load
