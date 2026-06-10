# /daily_reminder — Pre-session behavioral coaching

Generates a pre-session behavioral reminder synthesizing recurring lessons across
the last N trading sessions into standing rules with violation-rate evidence.
Prints to screen and saves to `artifacts/daily_reminders/TARGET_DATE.txt`.

Standalone command — **not** wired to `/daily_update`.

**Distinction from `/morning_report`:**
- `/morning_report` = yesterday's session summary + today's action items (single session)
- `/daily_reminder` = standing behavioral rules + violation-rate evidence across last N sessions

**Accepted flags (optional):**
- `--date YYYY-MM-DD` — target date; defaults to today.
- `--sessions N`      — number of prior sessions to analyze; defaults to 10.

---

## Steps

### 1. Parse arguments

Extract `--date` and `--sessions` from the arguments passed to this command.

- If `--date` is provided, validate it matches `YYYY-MM-DD` format. If invalid, stop:
  ```
  Error: --date must be in YYYY-MM-DD format (e.g. --date 2026-03-31)
  ```
- If `--date` is absent, default to today's date.
- If `--sessions` is provided, validate it is a positive integer. If invalid, stop:
  ```
  Error: --sessions must be a positive integer (e.g. --sessions 10)
  ```
- If `--sessions` is absent, default to 10.

Store `TARGET_DATE` (string, e.g. `2026-03-31`) and `N_SESSIONS` (integer) for all
subsequent steps.

---

### 2. Load session data (Python via Bash)

Run the following Python script via the Bash tool, substituting:
- `__TARGET_DATE__` → `TARGET_DATE`
- `__N_SESSIONS__` → `N_SESSIONS`

Capture the output.

```python
import sys, json
from pathlib import Path
from datetime import date

TARGET_DATE   = "__TARGET_DATE__"
N_SESSIONS    = int("__N_SESSIONS__")
ARTIFACTS_DIR = Path("artifacts/trading_analysis")

# ── Load last N JSON artifacts strictly before TARGET_DATE ────────────────────
try:
    target = date.fromisoformat(TARGET_DATE)
except ValueError:
    print(json.dumps({"error": f"Invalid date: {TARGET_DATE}"}))
    sys.exit(1)

all_files = sorted(ARTIFACTS_DIR.glob("????-??-??.json"), reverse=True)
sessions  = []
for fpath in all_files:
    try:
        file_date = date.fromisoformat(fpath.stem)
    except ValueError:
        continue
    if file_date >= target:
        continue
    try:
        data = json.loads(fpath.read_text())
        data["_date"] = fpath.stem
        sessions.append(data)
    except Exception as e:
        sys.stderr.write(f"Warning: could not parse {fpath}: {e}\n")
    if len(sessions) >= N_SESSIONS:
        break

# ── Aggregate metrics ──────────────────────────────────────────────────────────
chasing_count   = 0
chasing_known   = 0
or_dd_count     = 0
or_dd_known     = 0
disc_yes        = 0
disc_no         = 0
disc_na         = 0
action_items_all = []
verdicts_all     = []
most_recent_verdict = ""
most_recent_date    = ""

for s in sessions:
    obs = s.get("observations", {})
    or_ = s.get("opening_range", {})

    # Chasing
    ch = obs.get("chasing_detected")
    if ch is not None:
        chasing_known += 1
        if ch:
            chasing_count += 1

    # OR drawdown
    or_dd = or_.get("drawdown_concentrated")
    if or_dd is not None:
        or_dd_known += 1
        if or_dd:
            or_dd_count += 1

    # Discipline
    di = obs.get("discipline_improved", "N/A")
    if di == "Yes":
        disc_yes += 1
    elif di == "No":
        disc_no += 1
    else:
        disc_na += 1

    # Action items and verdicts from sessions with qualitative data
    has_qual = bool(obs.get("verdict") or obs.get("notes") or obs.get("observations"))
    if has_qual:
        items = obs.get("tomorrow_action_items", [])
        if isinstance(items, list):
            action_items_all.extend(items)
        elif isinstance(items, str) and items:
            action_items_all.append(items)
        verdict = obs.get("verdict", "")
        if verdict:
            verdicts_all.append({"date": s["_date"], "verdict": verdict})

    # Track most recent verdict
    if not most_recent_verdict:
        verdict = obs.get("verdict", "")
        if verdict:
            most_recent_verdict = verdict
            most_recent_date    = s["_date"]

# ── Build session summaries ────────────────────────────────────────────────────
session_summaries = []
for s in sessions:
    obs     = s.get("observations", {})
    or_     = s.get("opening_range", {})
    long_c  = s.get("long",  {}).get("count", 0)
    short_c = s.get("short", {}).get("count", 0)
    session_summaries.append({
        "date":                    s["_date"],
        "net_pnl":                 s.get("net_pnl", 0.0),
        "chasing_detected":        obs.get("chasing_detected"),
        "discipline_improved":     obs.get("discipline_improved", "N/A"),
        "or_drawdown_concentrated": or_.get("drawdown_concentrated"),
        "oversized_count":         s.get("oversized_positions", {}).get("count", 0)
                                   if isinstance(s.get("oversized_positions"), dict)
                                   else len(s.get("oversized_positions", []) or []),
        "has_qualitative":         bool(obs.get("verdict") or obs.get("notes")),
        "verdict":                 obs.get("verdict", ""),
        "tomorrow_action_items":   obs.get("tomorrow_action_items", []),
        "discipline_notes":        obs.get("notes", ""),
    })

result = {
    "sessions": session_summaries,
    "metrics": {
        "chasing_rate":       {"count": chasing_count, "total_known": chasing_known},
        "or_drawdown_rate":   {"count": or_dd_count,   "total_known": or_dd_known},
        "discipline_trend":   {"yes": disc_yes, "no": disc_no, "na": disc_na},
        "action_items_all":   action_items_all,
        "verdicts_all":       [v["verdict"] for v in verdicts_all],
        "most_recent_verdict": most_recent_verdict,
        "most_recent_date":    most_recent_date,
    },
}

print(json.dumps(result, indent=2))
```

If the script outputs `{"error": ...}`, print the error and stop.

Parse the JSON output into a `data` object with `data.sessions` and `data.metrics`.

If `data.sessions` is empty, print:
```
No session data found before TARGET_DATE. Run /daily_analysis to generate artifacts first.
```
and stop.

---

### 3. Generate reminder (Claude reasoning)

Using `data.metrics`, write the output in **exactly 5 sections** in this order.
**Format rules (strictly enforced):**
- Plain text only — NO markdown symbols (no `**`, no `#`, no `-`, no `*`)
- ALL CAPS section headers
- Lines MUST be ≤60 characters
- Suitable for Telegram paste

---

**Section 1 — CHASING DEFINITION** (hardcoded verbatim every time):

```
CHASING DEFINITION
Chasing = entering the same direction within
3 minutes of a losing trade, without a new
confirmed setup. Recognized by: 2+ consecutive
losses same direction in a short window, often
with escalating size. Two or more clusters in
a session = chasing session.
```

---

**Section 2 — STANDING RULES** (3 hardcoded rules, always verbatim):

```
STANDING RULES
1. CONSECUTIVE DIRECTION LIMIT
   Max 2 trades same direction, then 3-min
   pause. No re-entry until cumulative P&L
   on that side is not deeper in the red.

2. SIZE GATE (200 shares)
   Only when cumulative P&L is positive AND
   direction is confirmed by at least one
   prior winning trade. Size down to 100
   shares when cumulative P&L < $0.

3. OPENING RANGE (6:30-7:00 PST)
   100 shares max until direction confirmed.
   If Trade 1 loses, Trade 2 must match or
   go smaller. No countertrend trades in
   first 15 minutes.
```

---

**Section 3 — PATTERN ALERTS** — evaluate each rule using `data.metrics`:

For each of the 3 rules, compute:
- Rule 1 (chasing): use `metrics.chasing_rate` — `count / total_known`
- Rule 2 (size gate): use `oversized_count > 0` sessions from `sessions` data
- Rule 3 (OR drawdown): use `metrics.or_drawdown_rate` — `count / total_known`

Tiers (use `total_known` as denominator; fall back to `len(sessions)` if `total_known == 0`):
- CRITICAL: rate > 60%
- WARNING:  rate 30–60%
- OK:       rate < 30%

For each alert line:
- State: `RULE N - CRITICAL/WARNING/OK: <description> N/M sessions (X%)`
- Add 1–2 lines citing the most recent concrete example from `action_items_all`,
  `verdicts_all`, or the session list. If no concrete example is available, omit
  the example line. Do not fabricate examples.

Format under header:
```
PATTERN ALERTS (last N sessions)
RULE 1 - CRITICAL: ...
  ...
RULE 3 - CRITICAL: ...
  ...
RULE 2 - OK: ...
  ...
```

Sort: CRITICAL first, then WARNING, then OK.

---

**Section 4 — DISCIPLINE TREND** — from `metrics.discipline_trend`:

```
DISCIPLINE TREND (N qualitative sessions)
  Improved: N  Regressed: N  N/A: N
  Direction: <1 sentence directional assessment>
```

Total qualitative sessions = `yes + no` (exclude N/A from the directional count).

---

**Section 5 — TODAY'S FOCUS** — 1 sentence, ≤60 chars total:

- If `metrics.most_recent_verdict` is available, extract the second sentence (or
  most actionable clause) from it as the focus.
- Otherwise, state the most violated rule as the focus.

```
TODAY'S FOCUS
  <focus sentence, ≤60 chars>
```

---

**Wrap with header and footer:**

```
=== Daily Reminder: TARGET_DATE ===
Based on last N sessions (M with full analysis)

[CHASING DEFINITION section]

[STANDING RULES section]

[PATTERN ALERTS section]

[DISCIPLINE TREND section]

[TODAY'S FOCUS section]

Good trading.
=== END ===
```

Store the complete output as `REMINDER_TEXT`.

---

### 4. Save and print

**Ensure the output directory exists:**
```bash
mkdir -p artifacts/daily_reminders
```

Print `REMINDER_TEXT` to screen.

Save to `artifacts/daily_reminders/TARGET_DATE.txt`.

Print confirmation:
```
Saved: artifacts/daily_reminders/TARGET_DATE.txt
```
