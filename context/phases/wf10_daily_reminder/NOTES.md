# WF10 — /daily_reminder Command

## Phase ID: WF10
## Branch: feature/phase-wf10-daily-reminder
## Track: WF (docs/scripts only — no domain/adapter/schema/core_os changes)

## Objective

Add `/daily_reminder` command — pre-session behavioral coaching that synthesizes recurring
lessons across the last N sessions into standing rules with violation-rate evidence.

**Distinction from `/morning_report`:**
- `/morning_report` = yesterday's session summary + today's action items (single session)
- `/daily_reminder` = standing behavioral rules + violation-rate evidence across last N sessions
These are complementary, not overlapping.

## New file to create

`.claude/commands/daily_reminder.md`

## Output artifact

`artifacts/daily_reminders/YYYY-MM-DD.txt`

## Invocation

`/daily_reminder [--date YYYY-MM-DD] [--sessions N]`
- `--date` defaults to today
- `--sessions` defaults to 10

---

## Command Steps (implement exactly as specified)

### Step 1 — Parse `--date` and `--sessions`
Validate. Default to today/10.

### Step 2 — Load session data (Python via Bash)

Load last N JSON artifacts from `artifacts/trading_analysis/` strictly before `--date`, most recent first.
Output JSON with this structure:

```json
{
  "sessions": [...],
  "metrics": {
    "chasing_rate": {"count": N, "total_known": N},
    "or_drawdown_rate": {"count": N, "total_known": N},
    "discipline_trend": {"yes": N, "no": N, "na": N},
    "action_items_all": [...],
    "verdicts_all": [...],
    "most_recent_verdict": "...",
    "most_recent_date": "YYYY-MM-DD"
  }
}
```

Each session entry includes: date, net_pnl, chasing_detected, discipline_improved,
or_drawdown_concentrated, oversized_count, has_qualitative, verdict,
tomorrow_action_items, discipline_notes.

Only sessions with qualitative data contribute to `action_items_all`.
All sessions contribute to quantitative rates.

### Step 3 — Generate reminder (Claude reasoning)

Output has exactly 5 sections in this order:

**CHASING DEFINITION** (hardcoded verbatim every time):
> CHASING = entering the same direction within 3 minutes of a losing trade, without a new confirmed setup. Recognized by: 2+ consecutive losses same direction in a short window, often with escalating size. Two or more clusters in a session = chasing session.

**STANDING RULES** (3 hardcoded rules, always shown verbatim):

1. **CONSECUTIVE DIRECTION LIMIT** — Max 2 trades same direction, then mandatory 3-min pause. No re-entry until cumulative P&L on that side is not deeper in the red.
2. **SIZE GATE (200 shares)** — Only when cumulative P&L is positive AND direction is confirmed by at least one prior winning trade. Size down to 100 shares when cumulative P&L < $0.
3. **OPENING RANGE (6:30–7:00 PST)** — 100 shares max until direction confirmed. If Trade 1 loses, Trade 2 must match or go smaller. No countertrend trades in first 15 minutes.

**PATTERN ALERTS** — Claude evaluates each rule's current violation rate from loaded metrics:
- CRITICAL (>60% of known sessions), WARNING (30–60%), OK (<30%)
- For each alert, cite the most recent concrete example from sessions or action_items_all

**DISCIPLINE TREND** — from metrics.discipline_trend (Yes/No/NA counts, directional assessment)

**TODAY'S FOCUS** — 1 sentence (≤60 chars): distilled from most_recent_verdict sentence 2 if available, otherwise from the highest-violation rule.

**Format rules:**
- Plain text, ≤60 chars per line
- ALL CAPS section headers
- No markdown symbols (no **, no #, no -)
- Suitable for Telegram paste

### Step 4 — Save and print

```bash
mkdir -p artifacts/daily_reminders
```

Save to `artifacts/daily_reminders/TARGET_DATE.txt`.
Print output to screen. Confirm save.

---

## Sample Output Format

```
=== Daily Reminder: 2026-03-31 ===
Based on last 10 sessions (6 with full analysis)

CHASING DEFINITION
Chasing = same direction within 3 min of a loss,
without a new confirmed setup. Two or more clusters
in a session = chasing session.

STANDING RULES
1. CONSECUTIVE DIRECTION LIMIT
   Max 2 same-direction trades, then 3-min pause.
   No re-entry while cumulative P&L is still falling.

2. SIZE GATE (200 shares)
   Only when cumulative P&L is positive AND direction
   confirmed by a prior winning trade. 100 shares max
   when cumulative P&L < $0.

3. OPENING RANGE (6:30-7:00 PST)
   100 shares max until direction confirmed.
   If Trade 1 loses, Trade 2 must be same or smaller.
   No countertrend trades in first 15 minutes.

PATTERN ALERTS (last 10 sessions)
RULE 1 - CRITICAL: Chasing in 5/6 known sessions
  (83%). Last seen: 3-short cluster 07:36 and
  4-long cluster 09:19-09:22 on 2026-03-30.
RULE 3 - CRITICAL: OR drawdown concentrated in
  9/10 sessions (90%). Opening range is your
  highest-risk window every session.
RULE 2 - OK: Oversized positions profitable in
  last 2 uses. Size gate working when respected.

DISCIPLINE TREND (6 qualitative sessions)
  Improved: 3  Regressed: 1  N/A: 2
  Direction: positive but inconsistent.

TODAY'S FOCUS
  Cap same-direction runs at 2; pause 3 min before
  re-entry after back-to-back losses.

Good trading.
=== END ===
```

---

## Acceptance Criteria

- [ ] `.claude/commands/daily_reminder.md` created with all 4 steps
- [ ] `--date` and `--sessions` flags handled; defaults to today/10
- [ ] Python loader outputs JSON with all required fields; runs via Bash tool
- [ ] Output has all 5 sections in order
- [ ] Chasing definition and 3 standing rules hardcoded verbatim in Step 3
- [ ] Pattern alerts use CRITICAL/WARNING/OK tiers with concrete examples
- [ ] All lines ≤60 chars; plain text; no markdown; ALL CAPS headers
- [ ] Saves to `artifacts/daily_reminders/TARGET_DATE.txt`
- [ ] Career docs updated (5 files)
- [ ] Phase marked COMPLETE in `context/project_status.md`

---

## Autonomous Execution Sequence

1. `git checkout develop && git pull && git checkout -b feature/phase-wf10-daily-reminder`
2. Write `.claude/commands/daily_reminder.md` — commit: `feat(wf10): add /daily_reminder command`
3. Run `/phase_close`
4. Push branch; run `gh pr create --base integration --head feature/phase-wf10-daily-reminder --title "feat: WF10 – /daily_reminder command" --body-file artifacts/pr_prepare/pr_draft.md`
5. Write log to `artifacts/phase_runs/wf10_daily_reminder.log` (see log format below)

---

## Log Format

```
[WF10] Started: YYYY-MM-DD HH:MM:SS
[WF10] Step 1: git checkout develop && pull — OK
[WF10] Step 2: git checkout -b feature/phase-wf10-daily-reminder — OK
[WF10] Step 3: Write .claude/commands/daily_reminder.md — OK
[WF10] Step 4: commit feat(wf10) — OK (sha: xxxxxxx)
[WF10] Step 5: /phase_close — OK
        career docs committed (sha: xxxxxxx)
        COMPLETE heading committed (sha: xxxxxxx)
        AC checkboxes committed (sha: xxxxxxx)
        branch pushed to origin
[WF10] Step 6: gh pr create — OK
        PR URL: https://github.com/...
[WF10] COMPLETE: YYYY-MM-DD HH:MM:SS
```

On failure:
```
[WF10] FAILED at Step N: <error message>
[WF10] Stopped. No further steps executed.
```
