# /daily_analysis — Generate structured daily trading analysis

Generates a structured daily trading summary, prints it to screen, and saves
`YYYY-MM-DD.json` + `YYYY-MM-DD.md` to `artifacts/trading_analysis/`.

Standalone command — **not** wired to `/daily_update`.

**Accepted flag (optional):**
- `--date YYYY-MM-DD` — target date; defaults to today's date if omitted.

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

### 2. Load trades and compute quantitative metrics

Run the following Python script via the Bash tool, substituting `TARGET_DATE`
for the placeholder `__TARGET_DATE__`. Capture the output.

```python
import sys, json
import pandas as pd
from pathlib import Path
from datetime import datetime

TARGET_DATE = "__TARGET_DATE__"
JOURNAL_PATH = "data/output/journal.xlsx"

# ── Load trades ────────────────────────────────────────────────────────────────
try:
    df = pd.read_excel(JOURNAL_PATH, sheet_name="trades_derived")
except Exception as e:
    print(json.dumps({"error": f"Could not read {JOURNAL_PATH}: {e}"}))
    sys.exit(1)

# Ensure timestamps are datetime
df["open_timestamp"]  = pd.to_datetime(df["open_timestamp"])
df["close_timestamp"] = pd.to_datetime(df["close_timestamp"])

# Filter to target date (timestamps are already PST; compare date part)
target_dt = pd.Timestamp(TARGET_DATE).date()
day_df = df[df["open_timestamp"].dt.date == target_dt].copy()

if day_df.empty:
    print(json.dumps({"no_trades": True, "date": TARGET_DATE}))
    sys.exit(0)

# Sort chronologically by open_timestamp
day_df = day_df.sort_values("open_timestamp").reset_index(drop=True)

# ── Helper: format timestamp as HH:MM PST ─────────────────────────────────────
def fmt(ts):
    return pd.Timestamp(ts).strftime("%H:%M PST")

# ── Basic metrics ──────────────────────────────────────────────────────────────
net_pnl      = round(float(day_df["net_pnl"].sum()), 2)
trade_count  = len(day_df)
session_start = fmt(day_df["open_timestamp"].iloc[0])
session_end   = fmt(day_df["open_timestamp"].iloc[-1])

# ── Cumulative P&L series ──────────────────────────────────────────────────────
cum_pnl = day_df["net_pnl"].cumsum().round(2)

# Day high and low
high_idx = cum_pnl.idxmax()
low_idx  = cum_pnl.idxmin()
day_high_pnl  = round(float(cum_pnl[high_idx]), 2)
day_high_time = fmt(day_df["open_timestamp"][high_idx])
day_low_pnl   = round(float(cum_pnl[low_idx]), 2)
day_low_time  = fmt(day_df["open_timestamp"][low_idx])
went_positive = bool((cum_pnl > 0).any())

# ── Max drawdown (largest peak-to-trough decline) ─────────────────────────────
cum_arr = cum_pnl.values
max_dd = 0.0
dd_start_i = dd_end_i = 0
peak_i = 0
for i in range(len(cum_arr)):
    if cum_arr[i] > cum_arr[peak_i]:
        peak_i = i
    dd = cum_arr[peak_i] - cum_arr[i]
    if dd > max_dd:
        max_dd = dd
        dd_start_i = peak_i
        dd_end_i = i

# Root cause: worst single trade in the drawdown window
dd_window = day_df.iloc[dd_start_i : dd_end_i + 1]
root_idx  = dd_window["net_pnl"].idxmin()
root_row  = day_df.iloc[root_idx]
root_cause_str = (
    f"{root_row['symbol']} {root_row['side']} {int(root_row['total_quantity'])}sh "
    f"@ {root_row['avg_entry_price']:.2f} → {root_row['avg_exit_price']:.2f} "
    f"({root_row['net_pnl']:+.2f}) at {fmt(root_row['open_timestamp'])}"
)

max_drawdown = {
    "amount":     round(float(max_dd), 2),
    "start_time": fmt(day_df["open_timestamp"][dd_start_i]) if max_dd > 0 else "N/A",
    "end_time":   fmt(day_df["open_timestamp"][dd_end_i])   if max_dd > 0 else "N/A",
    "root_cause": root_cause_str if max_dd > 0 else "N/A",
}

# ── Max run-up (largest trough-to-peak increase) ──────────────────────────────
max_ru = 0.0
ru_start_i = ru_end_i = 0
trough_i = 0
for i in range(len(cum_arr)):
    if cum_arr[i] < cum_arr[trough_i]:
        trough_i = i
    ru = cum_arr[i] - cum_arr[trough_i]
    if ru > max_ru:
        max_ru = ru
        ru_start_i = trough_i
        ru_end_i   = i

max_runup = {
    "amount":     round(float(max_ru), 2),
    "start_time": fmt(day_df["open_timestamp"][ru_start_i]) if max_ru > 0 else "N/A",
    "end_time":   fmt(day_df["open_timestamp"][ru_end_i])   if max_ru > 0 else "N/A",
}

# ── Long / Short breakdown ────────────────────────────────────────────────────
def side_stats(side_name):
    s = day_df[day_df["side"] == side_name]
    if s.empty:
        return {"count": 0, "total_pnl": 0.0, "winners": 0, "losers": 0,
                "win_rate": 0.0, "avg_pnl": 0.0, "avg_win": 0.0, "avg_loss": 0.0}
    winners = int((s["net_pnl"] > 0).sum())
    losers  = int((s["net_pnl"] <= 0).sum())
    count   = len(s)
    win_pnls  = s[s["net_pnl"] > 0]["net_pnl"]
    loss_pnls = s[s["net_pnl"] <= 0]["net_pnl"]
    avg_win  = round(float(win_pnls.mean()), 2) if len(win_pnls) > 0 else 0.0
    avg_loss = round(float(loss_pnls.mean()), 2) if len(loss_pnls) > 0 else 0.0
    return {
        "count":     count,
        "total_pnl": round(float(s["net_pnl"].sum()), 2),
        "winners":   winners,
        "losers":    losers,
        "win_rate":  round(winners / count * 100, 1),
        "avg_pnl":   round(float(s["net_pnl"].mean()), 2),
        "avg_win":   avg_win,
        "avg_loss":  avg_loss,
    }

long_stats  = side_stats("LONG")
short_stats = side_stats("SHORT")

# ── Oversized positions (max_abs_position >= 200) ────────────────────────────
oversized_rows = day_df[day_df["max_abs_position"] >= 200]
oversized = []
for _, r in oversized_rows.iterrows():
    oversized.append({
        "time":        fmt(r["open_timestamp"]),
        "side":        r["side"],
        "qty":         int(r["max_abs_position"]),
        "entry_price": round(float(r["avg_entry_price"]), 4),
        "exit_price":  round(float(r["avg_exit_price"]), 4),
        "pnl":         round(float(r["net_pnl"]), 2),
    })

# ── Opening range 6:30–7:00 PST ───────────────────────────────────────────────
or_start = pd.Timestamp(TARGET_DATE + " 06:30:00")
or_end   = pd.Timestamp(TARGET_DATE + " 07:00:00")
or_df    = day_df[(day_df["open_timestamp"] >= or_start) &
                  (day_df["open_timestamp"] <  or_end)]
or_trade_count = len(or_df)

# Drawdown concentrated in OR: >50% of max drawdown occurred within opening range
or_pnl_loss = float(or_df[or_df["net_pnl"] < 0]["net_pnl"].sum()) if not or_df.empty else 0.0
or_pnl_win  = float(or_df[or_df["net_pnl"] > 0]["net_pnl"].sum()) if not or_df.empty else 0.0
or_net_pnl  = round(or_pnl_loss + or_pnl_win, 2)
if max_dd > 0 and not or_df.empty:
    dd_concentrated = bool(abs(or_pnl_loss) > (max_dd * 0.50))
else:
    dd_concentrated = False

# ORB setup: a trade opened at or just after 07:00 PST (within 5 min) after activity in OR
orb_window_start = pd.Timestamp(TARGET_DATE + " 07:00:00")
orb_window_end   = pd.Timestamp(TARGET_DATE + " 07:05:00")
orb_df = day_df[(day_df["open_timestamp"] >= orb_window_start) &
                (day_df["open_timestamp"] <= orb_window_end)]
orb_setup = bool(or_trade_count > 0 and not orb_df.empty)

opening_range = {
    "trade_count":           or_trade_count,
    "drawdown_concentrated": dd_concentrated,
    "orb_setup_appeared":    orb_setup,
    "or_total_loss":         round(or_pnl_loss, 2),
    "or_total_win":          round(or_pnl_win, 2),
    "or_net_pnl":            or_net_pnl,
}

# ── Raw trade list for qualitative analysis ───────────────────────────────────
trade_list = []
for i, (_, r) in enumerate(day_df.iterrows()):
    trade_list.append({
        "index":        i + 1,
        "symbol":       str(r["symbol"]),
        "side":         str(r["side"]),
        "qty":          int(r["max_abs_position"]),
        "entry":        round(float(r["avg_entry_price"]), 4),
        "exit":         round(float(r["avg_exit_price"]), 4),
        "net_pnl":      round(float(r["net_pnl"]), 2),
        "open_time":    fmt(r["open_timestamp"]),
        "close_time":   fmt(r["close_timestamp"]),
        "holding_min":  round(float(r["holding_minutes"]), 1),
        "cum_pnl":      round(float(cum_pnl.iloc[i]), 2),
    })

# ── Assemble output ───────────────────────────────────────────────────────────
result = {
    "date":           TARGET_DATE,
    "net_pnl":        net_pnl,
    "trade_count":    trade_count,
    "session_start":  session_start,
    "session_end":    session_end,
    "day_high_pnl":   day_high_pnl,
    "day_high_time":  day_high_time,
    "day_low_pnl":    day_low_pnl,
    "day_low_time":   day_low_time,
    "went_positive":  went_positive,
    "max_drawdown":   max_drawdown,
    "max_runup":      max_runup,
    "long":           long_stats,
    "short":          short_stats,
    "oversized_positions": oversized,
    "opening_range":  opening_range,
    "_trade_list":    trade_list,   # used for qualitative analysis; excluded from final JSON
}

print(json.dumps(result, indent=2))
```

If the script outputs `{"no_trades": true, ...}`, print:
```
No trades found for TARGET_DATE.
```
and stop.

If the script outputs `{"error": ...}`, print the error and stop.

Otherwise, parse the JSON output into a metrics object. Remove `_trade_list` from the
object before saving the final JSON artifact (it is used only for qualitative analysis
in the next step).

---

### 3. Generate qualitative observations

Using the `_trade_list` (chronological trade sequence with cumulative P&L) and the
computed metrics, reason through the following and produce values for each field:

**`directional_bias_correct`** (boolean)
Examine the long vs. short breakdown. If the winning side (higher total P&L) aligns
with the dominant directional move implied by the trade sequence, set `true`. If the
trader fought the tape (e.g., took more shorts on a day that moved up, and shorts lost
more), set `false`. Use the trade P&L distribution and cumulative curve shape.

**`chasing_detected`** (boolean)
Look for losers opened immediately after a prior loser — particularly trades opened
within 0–2 minutes of closing a losing trade, at a worse (extended) price.
If 2 or more instances appear, set `true`.

**`discipline_notes`** (string, 1–3 sentences)
Assess three specific factors:
1. **Size control** — were oversized positions (≥200 shares) profitable or did they
   amplify losses? Note if sizing was punished or rewarded.
2. **Revenge trading** — look for a cluster of trades (3+ trades in ≤10 minutes) that
   followed the session's worst trade or worst drawdown window. Flag if present.
3. **Stopping point quality** — did the trader stop at or near the daily low cumulative
   P&L, or continue trading to partially recover? Note if the final trades helped or hurt.

**`verdict`** (string, exactly 2 sentences)
- Sentence 1: one specific thing that was executed well.
- Sentence 2: the single most important thing to improve for next session.

**`discipline_improved`** (string: "Yes" / "No" / "N/A")
Check whether `artifacts/trading_analysis/` contains a JSON file for a prior date.
If no prior JSON exists, set "N/A".
If a prior JSON exists, load it and compare on 2+ dimensions:
- Was `chasing_detected` false when it was true before?
- Was `max_drawdown.amount` smaller than the prior session's?
- Were total losses from oversized positions smaller (or were there fewer oversized positions)?
If 2 or more dimensions improved, set "Yes". If 2 or more dimensions worsened, set "No". Otherwise "N/A".

**`tomorrow_action_items`** (list of 1–3 strings)
Based on the day's analysis, generate 1–3 specific, actionable items for the next session.
Each item must be a concrete instruction (e.g., "No trades in the first 5 minutes of OR if gap > 2%",
"Max position size 100 shares until drawdown < $200").
Draw from `chasing_detected`, oversized positions, `discipline_notes`, and the worst trade.

Construct the full `observations` block:

```json
{
  "directional_bias_correct": <bool>,
  "chasing_detected": <bool>,
  "discipline_notes": "<1–3 sentence assessment>",
  "verdict": "<2-sentence verdict>",
  "discipline_improved": "Yes" | "No" | "N/A",
  "tomorrow_action_items": ["<item 1>", "<item 2>"]
}
```

---

### 4. Print formatted summary to screen

Print the following sections using the computed metrics + generated observations.
Use the exact section headers shown. All P&L values formatted as `+$X.XX` / `-$X.XX`.
All times as `HH:MM PST`.

```
════════════════════════════════════════════════════════
  Daily Trading Analysis — YYYY-MM-DD
════════════════════════════════════════════════════════

── Overview ────────────────────────────────────────────
  Net P&L:       +$X.XX
  Trade Count:   N
  Session:       HH:MM PST → HH:MM PST

── P&L Curve ───────────────────────────────────────────
  Day High:      +$X.XX at HH:MM PST
  Day Low:       -$X.XX at HH:MM PST
  Went Positive: Yes / No

── Max Drawdown ────────────────────────────────────────
  Amount:        -$X.XX
  Window:        HH:MM PST → HH:MM PST
  Root Cause:    <root_cause string>

── Max Run-Up ──────────────────────────────────────────
  Amount:        +$X.XX
  Window:        HH:MM PST → HH:MM PST

── Long Breakdown ──────────────────────────────────────
  Trades:        N  (W winners / L losers — X.X% win rate)
  Total P&L:     +$X.XX
  Avg per Trade: +$X.XX
  Avg Win:       +$X.XX  |  Avg Loss: -$X.XX

── Short Breakdown ─────────────────────────────────────
  Trades:        N  (W winners / L losers — X.X% win rate)
  Total P&L:     +$X.XX
  Avg per Trade: +$X.XX
  Avg Win:       +$X.XX  |  Avg Loss: -$X.XX

── Oversized Positions (≥200 shares) ───────────────────
  [If none: "  None"]
  [For each: "  HH:MM PST  SIDE  Qty sh @ $entry → $exit  (+/-$X.XX)"]

── Opening Range (6:30–7:00 PST) ───────────────────────
  Trades in OR:          N
  Drawdown Concentrated: Yes / No
  ORB Setup at 7:00:     Yes / No

── Observations ────────────────────────────────────────
  Directional Bias Correct: Yes / No
  Chasing Detected:         Yes / No
  Discipline Improved:      Yes / No / N/A
  Tomorrow Action Items:
    1. <item 1>
    2. <item 2>
  Discipline Notes:
    <discipline_notes text, wrapped at 60 chars>

── Verdict ─────────────────────────────────────────────
  <verdict sentence 1>
  <verdict sentence 2>

════════════════════════════════════════════════════════
```

---

### 5. Save artifacts

**Ensure the output directory exists:**

```bash
mkdir -p artifacts/trading_analysis
```

**Save `artifacts/trading_analysis/YYYY-MM-DD.json`**

Build the final JSON object using the schema below. Populate every field from the
computed metrics and generated observations. Do **not** include `_trade_list`.

```json
{
  "date": "YYYY-MM-DD",
  "net_pnl": 0.00,
  "trade_count": 0,
  "session_start": "HH:MM PST",
  "session_end": "HH:MM PST",
  "day_high_pnl": 0.00,
  "day_high_time": "HH:MM PST",
  "day_low_pnl": 0.00,
  "day_low_time": "HH:MM PST",
  "went_positive": true,
  "max_drawdown": {
    "amount": 0.00,
    "start_time": "HH:MM PST",
    "end_time": "HH:MM PST",
    "root_cause": ""
  },
  "max_runup": {
    "amount": 0.00,
    "start_time": "HH:MM PST",
    "end_time": "HH:MM PST"
  },
  "long": {
    "count": 0, "total_pnl": 0.00, "winners": 0, "losers": 0,
    "win_rate": 0.00, "avg_pnl": 0.00, "avg_win": 0.00, "avg_loss": 0.00
  },
  "short": {
    "count": 0, "total_pnl": 0.00, "winners": 0, "losers": 0,
    "win_rate": 0.00, "avg_pnl": 0.00, "avg_win": 0.00, "avg_loss": 0.00
  },
  "oversized_positions": [],
  "opening_range": {
    "trade_count": 0,
    "drawdown_concentrated": false,
    "orb_setup_appeared": false
  },
  "observations": {
    "directional_bias_correct": true,
    "chasing_detected": false,
    "discipline_notes": "",
    "verdict": "",
    "discipline_improved": "N/A",
    "tomorrow_action_items": []
  }
}
```

Write this JSON to `artifacts/trading_analysis/YYYY-MM-DD.json`.

**Save `artifacts/trading_analysis/YYYY-MM-DD.md`**

Write the exact same formatted summary printed to screen in step 4 (verbatim)
to `artifacts/trading_analysis/YYYY-MM-DD.md`.

**Confirm both files were saved:**

```
Artifacts saved:
  artifacts/trading_analysis/YYYY-MM-DD.json
  artifacts/trading_analysis/YYYY-MM-DD.md
```
