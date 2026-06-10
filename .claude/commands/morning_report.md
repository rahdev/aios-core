# /morning_report — Generate Telegram-ready pre-market brief

Generates a pre-market morning brief based on the most recent daily
trading analysis artifact. Saves to `artifacts/morning_reports/YYYY-MM-DD.txt`
and prints the Telegram-ready text.

Standalone command — **not** wired to `/daily_update`.

**Accepted flag (optional):**
- `--date YYYY-MM-DD` — target date for the report (defaults to today)

---

## Steps

### 1. Parse date argument

Extract the `--date` value from the arguments passed to this command.
- If not provided, use today's date in `YYYY-MM-DD` format.
- Validate that the value matches `YYYY-MM-DD`. If invalid, stop:

```
Error: --date must be in YYYY-MM-DD format (e.g. --date 2026-03-13)
```

Store the target date string as `TARGET_DATE` for all subsequent steps.

---

### 2. Load prior session data

Run the following Python script via the Bash tool, substituting `TARGET_DATE`
for the placeholder `__TARGET_DATE__`. Capture the output.

```python
import sys, json
from pathlib import Path
from datetime import datetime, timedelta

TARGET_DATE = "__TARGET_DATE__"
ANALYSIS_DIR = Path("artifacts/trading_analysis")

# Find the most recent JSON before TARGET_DATE
target_dt = datetime.strptime(TARGET_DATE, "%Y-%m-%d").date()

candidates = sorted(ANALYSIS_DIR.glob("????-??-??.json"))
prior = None
for f in reversed(candidates):
    try:
        file_date = datetime.strptime(f.stem, "%Y-%m-%d").date()
        if file_date < target_dt:
            prior = f
            break
    except ValueError:
        continue

if prior is None:
    print(json.dumps({"no_prior": True}))
    sys.exit(0)

data = json.loads(prior.read_text())
data["_prior_date"] = prior.stem
print(json.dumps(data))
```

- If output is `{"no_prior": true}`, set prior data to `None`
  (report will note no prior session found).
- Otherwise parse the JSON as the prior session data.

---

### 3. Generate morning brief

Using the prior session data (or noting its absence), generate the
following Telegram-ready plain text. Keep lines ≤60 characters for
readability in Telegram.

**Result vs P&L rules:**
- Green if `net_pnl > 0`
- Red if `net_pnl < 0`
- Flat if `net_pnl == 0`

**Key Flags logic:**
- Emit `⚠ Chasing detected yesterday` if
  `observations.chasing_detected` is `true`.
- Emit `⚠ Oversized pos in prior session` if
  `oversized_positions` array is non-empty.
- Emit `⚠ Discipline regressed yesterday` if
  `observations.discipline_improved` is `"No"`.
- If none of the above apply, emit `✓ No major flags from prior session`.

**Tomorrow Action Items:** pull from
`observations.tomorrow_action_items` (up to 3 items).
If the array is empty or absent, print `  None recorded.`

**Today's Focus:** Write 1 assistant-generated sentence based on
`observations.verdict` sentence 2 and the action items. State the
single most important behavioral focus for today's session.
Keep the sentence ≤60 characters.

**Format (plain text, no markdown):**

```
=== Morning Brief: YYYY-MM-DD ===

Prior Session: PRIOR-DATE
  P&L:    +$X.XX  (N trades)
  Result: [Green / Red / Flat]

Key Flags:
  [flag lines, one per line, indented 2 spaces]

Tomorrow Action Items:
  1. <item 1>
  2. <item 2>  [if exists]
  3. <item 3>  [if exists]

Today's Focus:
  [1 sentence, ≤60 chars]

Good trading.
=== END ===
```

**If no prior session data** (`no_prior` was true), generate:

```
=== Morning Brief: YYYY-MM-DD ===

Prior Session: None found

Key Flags:
  No prior session data available.

Tomorrow Action Items:
  None recorded.

Today's Focus:
  Start clean, size conservatively.

Good trading.
=== END ===
```

---

### 4. Save and print

**Ensure output directory exists:**

```bash
mkdir -p artifacts/morning_reports
```

Save the generated text verbatim to
`artifacts/morning_reports/TARGET_DATE.txt`.

Print the full text to screen.

Print confirmation:

```
Saved: artifacts/morning_reports/YYYY-MM-DD.txt
```
