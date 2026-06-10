# Phase WF8 — Daily Intelligence Enhancement

WF-track phase. All changes are `.claude/commands/` files and `scripts/` only. No domain, adapter, core_os, or schema changes.

---

## Deliverables (5 files)

### 1. `.claude/commands/daily_analysis.md` — MODIFY

Add two new sections to the output and JSON schema.

**New JSON fields:**
```json
"discipline_improved": true | false | null,
"tomorrow_action_items": ["rule 1", "rule 2", "rule 3"]
```

**`discipline_improved` logic (add as a new Step 3.5 between qualitative observations and print):**
- Glob `artifacts/trading_analysis/YYYY-MM-DD.json` files, find the most recent date before TARGET_DATE
- If none found: set `discipline_improved = null`
- If found, compare 3 dimensions vs prior day:
  1. `chasing_detected`: false is better (true→false = improvement, false→true = regression)
  2. `directional_bias_correct`: true is better
  3. `max_drawdown.amount`: lower dollar value is better
- If 2 or more of the 3 dimensions improved: `discipline_improved = true`, else `false`

**`tomorrow_action_items` logic (generate in Step 3 qualitative observations, alongside existing fields):**
Generate a list of 3 specific rules for next session based on today's results. Use these triggers:
- If `chasing_detected == true`: "After 2 consecutive losses same direction: 15-min pause, no re-entry"
- If `directional_bias_correct == false`: "Observe tape 07:00–07:05 before first entry; no pre-market directional thesis"
- If `opening_range.drawdown_concentrated == true`: "Skip 06:30–07:00 entirely; start session at 07:00"
- If `max_drawdown.amount > 200`: "Hard stop: down -$100 resets max position size to 50sh for rest of session"
- If sum of oversized losses > sum of oversized wins (in dollar terms): "No 200sh sizing until cumulative P&L exceeds +$50"
- Always include at most 3 items, prioritizing by severity

**Add to printed summary (Step 4) — two new sections:**
```
── Discipline ────────────────────────────────────────────
  Discipline Improved:  Yes / No / N/A (first session)

── Tomorrow's Rules ──────────────────────────────────────
  1. <action_item_1>
  2. <action_item_2>
  3. <action_item_3>
```

**Add to JSON output (Step 5) — include both fields in the saved JSON:**
```json
"discipline_improved": true | false | null,
"tomorrow_action_items": ["...", "...", "..."]
```

---

### 2. `.claude/commands/weekly_analysis.md` — CREATE NEW

New command `/weekly_analysis`. No flags. Run any day; Friday adds a "Week Wrap" section.

**Step 1: Load daily JSON artifacts**
- Glob `artifacts/trading_analysis/YYYY-MM-DD.json` (exclude weekly files)
- Sort by date ascending, load all as list
- If fewer than 3 files: print "Insufficient data — need at least 3 sessions" and stop

**Step 2: Load trades and compute time-window breakdown**
Run Python against `data/output/journal.xlsx` sheet `trades_derived`:
- Filter to dates covered by the JSON artifacts
- For each trade assign a window based on `open_timestamp` hour:
  - `OR`: 06:30–06:59
  - `Early`: 07:00–07:59
  - `Mid`: 08:00–09:59
  - `Late`: 10:00+
- Group by: window, side (LONG/SHORT), day_of_week (Mon/Tue/Wed/Thu/Fri)
- For each group compute: trade count, winners, losers, win_rate, total_pnl, avg_pnl
- Also compute per-window totals (all sides combined)

**Step 3: Cross-day aggregations from JSON artifacts**
Compute from the list of daily JSON objects:
- `net_pnl_by_dow`: {Mon: X, Tue: X, ...} (sum of net_pnl for each day-of-week)
- `sessions_by_dow`: count of sessions per day-of-week
- `avg_pnl_by_dow`: net_pnl_by_dow / sessions_by_dow
- `win_rate_long_all`: aggregate long winners / total long trades across all sessions
- `win_rate_short_all`: same for short
- `avg_trade_count_by_pnl_tier`: bucket sessions by trade count (≤15, 16–40, 41+), compute avg net_pnl per bucket
- `chasing_rate`: count(chasing_detected == true) / total sessions with non-null observations
- `bias_accuracy_rate`: count(directional_bias_correct == true) / total sessions with non-null observations
- `discipline_improvement_rate`: count(discipline_improved == true) / eligible sessions
- `oversized_total_pnl`: sum all pnl values from oversized_positions arrays across all sessions
- `oversized_win_rate`: oversized winners / total oversized trades

**Step 4: Profitability metrics**
Compute from all trades (trades_derived):
- `expectancy_per_trade`: (overall win_rate × avg_win_pnl) − (overall loss_rate × avg_loss_pnl)
  - avg_win_pnl = mean net_pnl where net_pnl > 0
  - avg_loss_pnl = mean net_pnl where net_pnl <= 0 (as positive number)
- `rolling_30d_pnl`: sum of net_pnl for trades in last 30 calendar days
- `total_pnl_all_time`: sum of all net_pnl in trades_derived
- `session_profitability_rate`: count(sessions where net_pnl > 0) / total sessions, last 20 sessions
- `consecutive_profitable_days_current`: current streak of profitable sessions (from most recent)
- `consecutive_profitable_days_record`: longest streak ever

**Step 5: Generate recommendations**
Claude reasons over all computed metrics and generates:
- `best_time_window`: which window (OR/Early/Mid/Late) has highest avg_pnl — recommend it explicitly with exact times
- `optimal_max_trades`: based on trade count tiers — recommend the tier ceiling with best avg_pnl
- `best_day_of_week`: if any day has ≥2 sessions AND avg_pnl > 0, recommend it; else "insufficient data — need N more sessions per day"
- `direction_focus`: if win_rate_long_all vs win_rate_short_all differ by >15 percentage points, recommend focusing on the better side; else "trade both"
- `days_to_avoid`: any day-of-week with ≥2 sessions AND consistently negative avg_pnl
- `weekly_summary_verdict`: 2–3 sentences — what is working, what is the single most important structural improvement

**On Fridays (check if today is Friday):**
Add a "Week Wrap" section:
- Best performing day of current week (by net_pnl)
- Best performing day across all sessions (by avg_pnl, min 2 sessions)
- One recommendation for next week based on patterns

**Step 6: Print formatted summary**
```
════════════════════════════════════════════════════════
  Weekly Trading Analysis — N sessions (YYYY-MM-DD to YYYY-MM-DD)
════════════════════════════════════════════════════════

── Profitability ───────────────────────────────────────
  Expectancy per Trade:  +$X.XX / -$X.XX
  Total P&L (all time):  +$X.XX
  Rolling 30d P&L:       +$X.XX
  Session Win Rate:       X.X% (last 20 sessions)
  Profitable Streak:      N days current | N days record

── Time Window Performance ─────────────────────────────
  OR    (06:30–07:00): N trades | X.X% WR | avg $X.XX/trade
  Early (07:00–08:00): N trades | X.X% WR | avg $X.XX/trade
  Mid   (08:00–10:00): N trades | X.X% WR | avg $X.XX/trade
  Late  (10:00+):      N trades | X.X% WR | avg $X.XX/trade

── Direction Performance ───────────────────────────────
  Long:  N trades | X.X% WR | avg $X.XX/trade | total $X.XX
  Short: N trades | X.X% WR | avg $X.XX/trade | total $X.XX

── Day of Week ─────────────────────────────────────────
  Mon: N sessions | avg $X.XX/session
  Tue: N sessions | avg $X.XX/session
  Wed: N sessions | avg $X.XX/session
  Thu: N sessions | avg $X.XX/session
  Fri: N sessions | avg $X.XX/session

── Trade Count vs P&L ──────────────────────────────────
  ≤15 trades:   N sessions | avg $X.XX/session
  16–40 trades: N sessions | avg $X.XX/session
  41+ trades:   N sessions | avg $X.XX/session

── Behavioral Trends ───────────────────────────────────
  Chasing Rate:            X.X% of sessions
  Directional Bias Accuracy: X.X% of sessions
  Discipline Improving:    X.X% of recent sessions

── Oversized Positions (200sh+) ────────────────────────
  Total P&L:  +$X.XX
  Win Rate:   X.X%

── Recommendations ─────────────────────────────────────
  Best Time Window:  <window> (HH:MM–HH:MM)
  Optimal Max Trades: N per session
  Best Day to Trade:  <day> / Insufficient data
  Direction Focus:    Long / Short / Both
  Days to Avoid:      <day> / None identified

── Verdict ─────────────────────────────────────────────
  <weekly_summary_verdict — 2–3 sentences>

[── Week Wrap (Fridays only) ───────────────────────────
  Best day this week:   <day> ($X.XX)
  Best day all-time:    <day> (avg $X.XX, N sessions)
  Next week focus:      <1-sentence recommendation>]

════════════════════════════════════════════════════════
```

**Step 7: Save artifacts**
- `artifacts/trading_analysis/weekly_YYYY-WNN.json` (all computed metrics + recommendations)
- `artifacts/trading_analysis/weekly_YYYY-WNN.md` (verbatim printed summary)
- Print confirmation of both paths

---

### 3. `.claude/commands/morning_report.md` — CREATE NEW

New command `/morning_report`. No flags. Reads most recent daily analysis and generates a Telegram-ready pre-market briefing.

**Step 1: Load data**
- Glob `artifacts/trading_analysis/YYYY-MM-DD.json`, find most recent file
- If no daily JSON exists: print "No daily analysis found. Run /daily_analysis first." and stop
- Load daily JSON
- Glob `artifacts/trading_analysis/weekly_*.json`, load most recent weekly if exists

**Step 2: Generate Telegram briefing**
Generate a plain text briefing using the following format EXACTLY. No markdown (no ##, **, etc.). No emojis. ≤200 words. Neutral phrasing only — no financial advice, no promises.

```
[YYYY-MM-DD Pre-Market Brief]

Yesterday (MM/DD): <net_pnl signed> | <trade_count> trades | Discipline Improved: Yes/No/N/A

Flags:
- <flag 1: derive from chasing_detected, directional_bias_correct, OR drawdown, oversized losses>
- <flag 2 if applicable>
- <flag 3 if applicable — omit if fewer flags>

Today's Rules:
1. <tomorrow_action_items[0] from yesterday's JSON>
2. <tomorrow_action_items[1] from yesterday's JSON>
3. <tomorrow_action_items[2] from yesterday's JSON>

Session Plan: Trade 07:00-08:30 PST | Max <optimal_max_trades from weekly JSON, or 15 if no weekly> trades

Pattern: <1 sentence from weekly data — e.g. "Early window (07:00-08:00) shows X.X% win rate vs OR X.X%.">

Focus: <1-sentence neutral framing — e.g. "Pattern shows post-OR entries have higher win rate; let tape show direction before first entry.">
```

If `tomorrow_action_items` is missing from the daily JSON (older backfilled sessions): derive 3 rules from the available flags (chasing_detected, directional_bias_correct, opening_range.drawdown_concentrated).

**Step 3: Print to screen**
Print the briefing verbatim.

**Step 4: Save artifact**
- `mkdir -p artifacts/morning_reports`
- Save to `artifacts/morning_reports/YYYY-MM-DD.txt` (date = today's date, not the prior session date)
- Print: `Morning report saved: artifacts/morning_reports/YYYY-MM-DD.txt`

---

### 4. `scripts/backfill_analysis.py` — CREATE NEW

Standalone Python script. Populates quantitative-only JSON artifacts for all historical trading dates.

```python
#!/usr/bin/env python3
"""
Backfill daily analysis JSON artifacts for all historical trading dates.
Computes quantitative metrics only (no Claude qualitative observations).
Run once after WF8 to populate the pattern engine.
"""
import sys, json
from pathlib import Path
import pandas as pd

JOURNAL_PATH = Path("data/output/journal.xlsx")
ARTIFACT_DIR = Path("artifacts/trading_analysis")

def fmt(ts):
    return pd.Timestamp(ts).strftime("%H:%M PST")

def compute_metrics(day_df, target_date_str):
    """Compute all quantitative metrics for a single trading day. Returns dict."""
    day_df = day_df.sort_values("open_timestamp").reset_index(drop=True)
    TARGET_DATE = target_date_str

    net_pnl = round(float(day_df["net_pnl"].sum()), 2)
    trade_count = len(day_df)
    session_start = fmt(day_df["open_timestamp"].iloc[0])
    session_end = fmt(day_df["open_timestamp"].iloc[-1])

    cum_pnl = day_df["net_pnl"].cumsum().round(2)
    high_idx = cum_pnl.idxmax()
    low_idx = cum_pnl.idxmin()
    day_high_pnl = round(float(cum_pnl[high_idx]), 2)
    day_high_time = fmt(day_df["open_timestamp"][high_idx])
    day_low_pnl = round(float(cum_pnl[low_idx]), 2)
    day_low_time = fmt(day_df["open_timestamp"][low_idx])
    went_positive = bool((cum_pnl > 0).any())

    cum_arr = cum_pnl.values
    max_dd = 0.0
    dd_start_i = dd_end_i = peak_i = 0
    for i in range(len(cum_arr)):
        if cum_arr[i] > cum_arr[peak_i]:
            peak_i = i
        dd = cum_arr[peak_i] - cum_arr[i]
        if dd > max_dd:
            max_dd = dd; dd_start_i = peak_i; dd_end_i = i

    dd_window = day_df.iloc[dd_start_i:dd_end_i + 1]
    root_idx = dd_window["net_pnl"].idxmin()
    root_row = day_df.iloc[root_idx]
    root_cause_str = (
        f"{root_row['symbol']} {root_row['side']} {int(root_row['total_quantity'])}sh "
        f"@ {root_row['avg_entry_price']:.2f} \u2192 {root_row['avg_exit_price']:.2f} "
        f"({root_row['net_pnl']:+.2f}) at {fmt(root_row['open_timestamp'])}"
    )
    max_drawdown = {
        "amount": round(float(max_dd), 2),
        "start_time": fmt(day_df["open_timestamp"][dd_start_i]) if max_dd > 0 else "N/A",
        "end_time": fmt(day_df["open_timestamp"][dd_end_i]) if max_dd > 0 else "N/A",
        "root_cause": root_cause_str if max_dd > 0 else "N/A",
    }

    max_ru = 0.0
    ru_start_i = ru_end_i = trough_i = 0
    for i in range(len(cum_arr)):
        if cum_arr[i] < cum_arr[trough_i]:
            trough_i = i
        ru = cum_arr[i] - cum_arr[trough_i]
        if ru > max_ru:
            max_ru = ru; ru_start_i = trough_i; ru_end_i = i
    max_runup = {
        "amount": round(float(max_ru), 2),
        "start_time": fmt(day_df["open_timestamp"][ru_start_i]) if max_ru > 0 else "N/A",
        "end_time": fmt(day_df["open_timestamp"][ru_end_i]) if max_ru > 0 else "N/A",
    }

    def side_stats(side_name):
        s = day_df[day_df["side"] == side_name]
        if s.empty:
            return {"count": 0, "total_pnl": 0.0, "winners": 0, "losers": 0, "win_rate": 0.0, "avg_pnl": 0.0}
        winners = int((s["net_pnl"] > 0).sum())
        losers = int((s["net_pnl"] <= 0).sum())
        count = len(s)
        return {"count": count, "total_pnl": round(float(s["net_pnl"].sum()), 2),
                "winners": winners, "losers": losers,
                "win_rate": round(winners / count * 100, 1),
                "avg_pnl": round(float(s["net_pnl"].mean()), 2)}

    oversized_rows = day_df[day_df["max_abs_position"] >= 200]
    oversized = []
    for _, r in oversized_rows.iterrows():
        oversized.append({"time": fmt(r["open_timestamp"]), "side": r["side"],
                          "qty": int(r["max_abs_position"]),
                          "entry_price": round(float(r["avg_entry_price"]), 4),
                          "exit_price": round(float(r["avg_exit_price"]), 4),
                          "pnl": round(float(r["net_pnl"]), 2)})

    or_start = pd.Timestamp(TARGET_DATE + " 06:30:00")
    or_end = pd.Timestamp(TARGET_DATE + " 07:00:00")
    or_df = day_df[(day_df["open_timestamp"] >= or_start) & (day_df["open_timestamp"] < or_end)]
    or_trade_count = len(or_df)
    if max_dd > 0 and not or_df.empty:
        or_pnl_loss = float(or_df[or_df["net_pnl"] < 0]["net_pnl"].sum())
        dd_concentrated = bool(abs(or_pnl_loss) > (max_dd * 0.50))
    else:
        dd_concentrated = False
    orb_window_start = pd.Timestamp(TARGET_DATE + " 07:00:00")
    orb_window_end = pd.Timestamp(TARGET_DATE + " 07:05:00")
    orb_df = day_df[(day_df["open_timestamp"] >= orb_window_start) & (day_df["open_timestamp"] <= orb_window_end)]
    orb_setup = bool(or_trade_count > 0 and not orb_df.empty)

    return {
        "date": TARGET_DATE,
        "net_pnl": net_pnl,
        "trade_count": trade_count,
        "session_start": session_start,
        "session_end": session_end,
        "day_high_pnl": day_high_pnl,
        "day_high_time": day_high_time,
        "day_low_pnl": day_low_pnl,
        "day_low_time": day_low_time,
        "went_positive": went_positive,
        "max_drawdown": max_drawdown,
        "max_runup": max_runup,
        "long": side_stats("LONG"),
        "short": side_stats("SHORT"),
        "oversized_positions": oversized,
        "opening_range": {
            "trade_count": or_trade_count,
            "drawdown_concentrated": dd_concentrated,
            "orb_setup_appeared": orb_setup,
        },
        "observations": None,
        "discipline_improved": None,
        "tomorrow_action_items": None,
    }

def main():
    if not JOURNAL_PATH.exists():
        print(f"Error: {JOURNAL_PATH} not found.")
        sys.exit(1)

    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)

    print(f"Loading trades_derived from {JOURNAL_PATH}...")
    df = pd.read_excel(JOURNAL_PATH, sheet_name="trades_derived")
    df["open_timestamp"] = pd.to_datetime(df["open_timestamp"])
    df["close_timestamp"] = pd.to_datetime(df["close_timestamp"])

    # Stock trades only (exclude options - they have NaN for many price fields)
    # Filter: must have valid avg_entry_price and avg_exit_price
    df = df[df["avg_entry_price"].notna() & df["avg_exit_price"].notna()]

    all_dates = sorted(df["open_timestamp"].dt.date.unique())
    print(f"Found {len(all_dates)} trading dates in journal.")

    existing = {p.stem for p in ARTIFACT_DIR.glob("????-??-??.json")}
    to_backfill = [d for d in all_dates if str(d) not in existing]
    print(f"Already have {len(existing)} artifacts. Backfilling {len(to_backfill)} dates.\n")

    if not to_backfill:
        print("All dates already have artifacts. Nothing to backfill.")
        return

    total_pnl = 0.0
    backfilled = 0
    skipped = 0

    for date in to_backfill:
        date_str = str(date)
        day_df = df[df["open_timestamp"].dt.date == date].copy()
        if day_df.empty:
            skipped += 1
            continue

        metrics = compute_metrics(day_df, date_str)
        out_path = ARTIFACT_DIR / f"{date_str}.json"
        with open(out_path, "w") as f:
            json.dump(metrics, f, indent=2)

        total_pnl += metrics["net_pnl"]
        backfilled += 1
        sign = "+" if metrics["net_pnl"] >= 0 else ""
        print(f"  Backfilled {date_str}  ({metrics['trade_count']} trades, {sign}${metrics['net_pnl']:.2f})")

    print(f"\nBackfill complete: {backfilled} sessions added, {skipped} skipped (no trades).")
    sign = "+" if total_pnl >= 0 else ""
    print(f"Total P&L across backfilled sessions: {sign}${total_pnl:.2f}")

if __name__ == "__main__":
    main()
```

---

### 5. `scripts/run_phase.py` — MODIFY: add `--spec-file` argument

Add an optional third argument `--spec-file <path>` to the CLI:
```
python scripts/run_phase.py WF8 daily-intelligence --spec-file ~/specs/wf8.md
```

**Behavior:**
- If `--spec-file` is provided: read the file contents, write them to `context/phases/<id>_<slug>/NOTES.md` (creating the directory if needed), then proceed as normal
- The NOTES.md read that follows immediately after will pick up the newly written spec
- Fully backward compatible: if `--spec-file` is NOT provided, behavior is unchanged

**Implementation:** Add argparse or simple sys.argv parsing for `--spec-file`. Parse it before the NOTES.md read. If the spec file path doesn't exist: exit with a clear error message.

---

## Post-Implementation Step (IMPORTANT)

After `pytest -q` passes and before running `/phase_close`:

**Run the backfill script:**
```bash
source .venv/bin/activate && python scripts/backfill_analysis.py
```

Confirm it completes without error and prints a summary showing N sessions backfilled. This populates all historical JSON artifacts so `/weekly_analysis` has real data when first run.

---

## Acceptance Criteria

- [ ] `.claude/commands/daily_analysis.md` — outputs `discipline_improved` (Yes/No/N/A) and `tomorrow_action_items` in JSON and printed summary
- [ ] `.claude/commands/weekly_analysis.md` — reads all daily JSONs, computes day-of-week + time-window + direction + profitability metrics; on Fridays adds Week Wrap section
- [ ] `.claude/commands/morning_report.md` — generates Telegram-ready plain text brief, saves to `artifacts/morning_reports/YYYY-MM-DD.txt`
- [ ] `scripts/backfill_analysis.py` — backfills quantitative JSON artifacts for all historical dates, prints summary
- [ ] `scripts/run_phase.py` — accepts optional `--spec-file <path>` argument, writes to NOTES.md, backward compatible
- [ ] `python scripts/backfill_analysis.py` runs successfully on the feature branch
- [ ] `pytest -q` passes (WF-track, no new tests required)
