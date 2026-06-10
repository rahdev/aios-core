# /weekly_analysis — Generate structured weekly trading analysis

Generates a structured weekly trading summary from saved daily JSON artifacts,
prints it to screen, and saves a `.md` to `artifacts/weekly_analysis/`.

Standalone command — **not** wired to `/daily_update`.

**Accepted flags (optional):**
- `--date YYYY-MM-DD` — any date within the target week; defaults to today's date if omitted.
- `--all-time` — analyse all sessions across all available JSON artifacts instead of a single week.

---

## Steps

### 1. Parse arguments

Extract `--date` and `--all-time` from the arguments passed to this command.

**`--all-time` mode:**
- If the `--all-time` flag is present, set `MODE = "all_time"`.
- `--date` is ignored in all-time mode.
- Set `WEEK_MONDAY = ""` and `WEEK_FRIDAY = ""` (unused).

**Weekly mode (default):**
- If `--all-time` is absent, set `MODE = "weekly"`.
- Extract `--date`; if not provided, use today's date.
- Validate `YYYY-MM-DD` format. If invalid, stop:
  ```
  Error: --date must be in YYYY-MM-DD format (e.g. --date 2026-03-13)
  ```
- Compute:
  - `WEEK_MONDAY` = Monday of the week containing `--date` (ISO weekday 1).
  - `WEEK_FRIDAY` = Friday of that week (ISO weekday 5).

Store `MODE`, `WEEK_MONDAY`, and `WEEK_FRIDAY` for all subsequent steps.

---

### 2. Load daily JSON artifacts and compute metrics

Run the following Python script via the Bash tool, substituting:
- `__MODE__` → `MODE`
- `__WEEK_MONDAY__` → `WEEK_MONDAY`
- `__WEEK_FRIDAY__` → `WEEK_FRIDAY`

Capture the output.

```python
import sys, json
import pandas as pd
from pathlib import Path
from datetime import date, timedelta

MODE         = "__MODE__"
WEEK_MONDAY  = "__WEEK_MONDAY__"
WEEK_FRIDAY  = "__WEEK_FRIDAY__"
ARTIFACTS_DIR = Path("artifacts/trading_analysis")
JOURNAL_PATH  = "data/output/journal.xlsx"

DAY_NAMES = {0: "Mon", 1: "Tue", 2: "Wed", 3: "Thu", 4: "Fri"}

# ── Load daily JSON artifacts ──────────────────────────────────────────────────
if MODE == "all_time":
    all_files = sorted(ARTIFACTS_DIR.glob("????-??-??.json"))
    days = []
    for fpath in all_files:
        try:
            data = json.loads(fpath.read_text())
            data["_date_obj"] = fpath.stem
            days.append(data)
        except Exception as e:
            sys.stderr.write(f"Warning: could not parse {fpath}: {e}\n")
else:
    monday = date.fromisoformat(WEEK_MONDAY)
    friday = date.fromisoformat(WEEK_FRIDAY)
    week_dates = [monday + timedelta(days=i) for i in range(5)]
    days = []
    for d in week_dates:
        fpath = ARTIFACTS_DIR / f"{d.isoformat()}.json"
        if fpath.exists():
            try:
                data = json.loads(fpath.read_text())
                data["_date_obj"] = d.isoformat()
                days.append(data)
            except Exception as e:
                sys.stderr.write(f"Warning: could not parse {fpath}: {e}\n")

if not days:
    key = "all_time" if MODE == "all_time" else WEEK_MONDAY
    print(json.dumps({"no_data": True, "key": key}))
    sys.exit(0)

# ── Day breakdown ──────────────────────────────────────────────────────────────
day_breakdown = []
for d in days:
    d_obj    = date.fromisoformat(d["_date_obj"])
    long_w   = d.get("long",  {}).get("winners", 0)
    short_w  = d.get("short", {}).get("winners", 0)
    long_c   = d.get("long",  {}).get("count", 0)
    short_c  = d.get("short", {}).get("count", 0)
    total_c  = long_c + short_c
    total_w  = long_w + short_w
    win_rate = round(total_w / total_c * 100, 1) if total_c > 0 else 0.0
    day_breakdown.append({
        "date":        d["_date_obj"],
        "day_name":    DAY_NAMES[d_obj.weekday()],
        "net_pnl":     d.get("net_pnl", 0.0),
        "trade_count": total_c,
        "win_rate":    win_rate,
    })

# ── Direction profitability ────────────────────────────────────────────────────
def sum_direction(key):
    total_pnl   = round(sum(d.get(key, {}).get("total_pnl", 0.0) for d in days), 2)
    trade_count = sum(d.get(key, {}).get("count", 0) for d in days)
    winners     = sum(d.get(key, {}).get("winners", 0) for d in days)
    avg_pnl     = round(total_pnl / trade_count, 2) if trade_count > 0 else 0.0
    win_rate    = round(winners / trade_count * 100, 1) if trade_count > 0 else 0.0
    return {"total_pnl": total_pnl, "trade_count": trade_count,
            "winners": winners, "avg_pnl": avg_pnl, "win_rate": win_rate}

long_agg  = sum_direction("long")
short_agg = sum_direction("short")

if abs(long_agg["total_pnl"] - short_agg["total_pnl"]) < 10.0:
    direction_edge = "Neutral"
elif long_agg["total_pnl"] >= short_agg["total_pnl"]:
    direction_edge = "Long"
else:
    direction_edge = "Short"

# ── Profitability summary ──────────────────────────────────────────────────────
all_pnls      = [d.get("net_pnl", 0.0) for d in days]
total_pnl     = round(sum(all_pnls), 2)
total_trades  = sum(db["trade_count"] for db in day_breakdown)
win_days      = sum(1 for p in all_pnls if p > 0)
loss_days     = sum(1 for p in all_pnls if p <= 0)
best_day_idx  = all_pnls.index(max(all_pnls))
worst_day_idx = all_pnls.index(min(all_pnls))
best_day      = {"date": days[best_day_idx]["_date_obj"],  "pnl": round(max(all_pnls), 2)}
worst_day     = {"date": days[worst_day_idx]["_date_obj"], "pnl": round(min(all_pnls), 2)}
avg_daily_pnl = round(total_pnl / len(days), 2)

# ── Day-of-week aggregation (all-time: group by weekday) ──────────────────────
dow_pnl    = {n: 0.0 for n in DAY_NAMES.values()}
dow_days   = {n: 0   for n in DAY_NAMES.values()}
for db in day_breakdown:
    dn = db["day_name"]
    dow_pnl[dn]  = round(dow_pnl[dn] + db["net_pnl"], 2)
    dow_days[dn] += 1
dow_avg = {n: round(dow_pnl[n] / dow_days[n], 2) if dow_days[n] > 0 else 0.0
           for n in dow_pnl}

# ── Opening range ──────────────────────────────────────────────────────────────
or_days_with_trades           = sum(1 for d in days if d.get("opening_range", {}).get("trade_count", 0) > 0)
or_heavy_days                 = sum(1 for d in days if d.get("opening_range", {}).get("trade_count", 0) > 3)
or_drawdown_concentrated_days = sum(1 for d in days if d.get("opening_range", {}).get("drawdown_concentrated", False))

# ── Discipline metrics ─────────────────────────────────────────────────────────
chasing_days   = sum(1 for d in days if d.get("observations", {}).get("chasing_detected", False))
discipline_yes = sum(1 for d in days if d.get("observations", {}).get("discipline_improved", "N/A") == "Yes")
discipline_no  = sum(1 for d in days if d.get("observations", {}).get("discipline_improved", "N/A") == "No")
discipline_na  = sum(1 for d in days if d.get("observations", {}).get("discipline_improved", "N/A") == "N/A")

# ── Expectancy (from journal — per-trade P&L) ─────────────────────────────────
expectancy_data = {"expectancy": 0.0, "avg_win": 0.0, "avg_loss": 0.0,
                   "win_rate": 0.0, "trade_count": 0, "error": None}
try:
    df = pd.read_excel(JOURNAL_PATH, sheet_name="trades_derived")
    df["open_timestamp"] = pd.to_datetime(df["open_timestamp"])
    df = df[df["avg_entry_price"].notna() & df["avg_exit_price"].notna()]

    if MODE == "all_time":
        trade_df = df
    else:
        session_dates = {date.fromisoformat(d["_date_obj"]) for d in days}
        trade_df = df[df["open_timestamp"].dt.date.isin(session_dates)]

    pnls     = trade_df["net_pnl"].dropna()
    winners  = pnls[pnls > 0]
    losers   = pnls[pnls <= 0]
    n_total  = len(pnls)
    if n_total > 0:
        wr       = len(winners) / n_total
        lr       = len(losers)  / n_total
        avg_w    = round(float(winners.mean()), 2) if len(winners) > 0 else 0.0
        avg_l    = round(float(losers.mean()),  2) if len(losers)  > 0 else 0.0
        exp      = round(wr * avg_w + lr * avg_l, 2)
        expectancy_data = {
            "expectancy":  exp,
            "avg_win":     avg_w,
            "avg_loss":    avg_l,
            "win_rate":    round(wr * 100, 1),
            "trade_count": n_total,
            "error":       None,
        }
except Exception as e:
    expectancy_data["error"] = str(e)

# ── Is today Friday or week complete? (weekly mode only) ──────────────────────
today = date.today()
if MODE == "all_time":
    is_friday_or_complete = True
else:
    friday = date.fromisoformat(WEEK_FRIDAY)
    is_friday_or_complete = (
        today.weekday() == 4 or today >= friday or len(days) == 5
    )

# ── Assemble output ───────────────────────────────────────────────────────────
result = {
    "mode":          MODE,
    "week_monday":   WEEK_MONDAY,
    "week_friday":   WEEK_FRIDAY,
    "trading_days":  len(days),
    "is_friday_or_complete": is_friday_or_complete,
    "day_breakdown": day_breakdown,
    "dow_summary":   [{"day": n, "total_pnl": dow_pnl[n], "sessions": dow_days[n], "avg_pnl": dow_avg[n]}
                      for n in ["Mon","Tue","Wed","Thu","Fri"]],
    "long":          long_agg,
    "short":         short_agg,
    "direction_edge": direction_edge,
    "profitability": {
        "total_pnl":    total_pnl,
        "total_trades": total_trades,
        "win_days":     win_days,
        "loss_days":    loss_days,
        "best_day":     best_day,
        "worst_day":    worst_day,
        "avg_daily_pnl": avg_daily_pnl,
    },
    "opening_range": {
        "days_with_or_trades":        or_days_with_trades,
        "or_heavy_days":              or_heavy_days,
        "drawdown_concentrated_days": or_drawdown_concentrated_days,
    },
    "discipline": {
        "chasing_days":   chasing_days,
        "total_days":     len(days),
        "discipline_yes": discipline_yes,
        "discipline_no":  discipline_no,
        "discipline_na":  discipline_na,
    },
    "expectancy": expectancy_data,
}

print(json.dumps(result, indent=2))
```

If the script outputs `{"no_data": true, ...}`, print:
```
No trading data found.
```
and stop.

Otherwise, parse the JSON output into a `metrics` object.

---

### 3. Generate qualitative summary

**Weekly mode:** Only perform if `metrics.is_friday_or_complete` is `true`.

**All-time mode:** Always perform.

Using all computed metrics, write a 2–3 sentence summary (`WRAP_TEXT`) covering:
1. **Key pattern** — dominant behavioral or P&L pattern across the sessions analysed.
   For all-time: reference the best/worst days, trade count trend, direction edge, OR concentration rate.
2. **Biggest discipline issue** — most problematic metric (chasing rate, OR drawdown concentration,
   discipline_improved trend). State the specific count/percentage.
3. **One focus** — single concrete behavioral target for the next session(s).

For all-time mode, also note whether `expectancy` is positive or negative and what it implies.

Store as `WRAP_TEXT`.

---

### 4. Print formatted summary to screen

**All P&L values:** `+$X.XX` / `-$X.XX`. All percentages: `X.X%`.

#### Weekly mode output:

```
════════════════════════════════════════════════════════
  Weekly Trading Analysis — Week of WEEK_MONDAY
════════════════════════════════════════════════════════

── Week Overview ───────────────────────────────────────
  Period:        Mon WEEK_MONDAY → Fri WEEK_FRIDAY
  Trading Days:  N
  Total P&L:     +$X.XX
  Total Trades:  N
  Win Days:      N / N
  Best Day:      YYYY-MM-DD  +$X.XX
  Worst Day:     YYYY-MM-DD  -$X.XX
  Avg Daily P&L: +$X.XX

── Day-of-Week Breakdown ───────────────────────────────
  Mon  YYYY-MM-DD   +$X.XX   N trades   X.X% win rate
  Tue  (no data)
  Wed  YYYY-MM-DD   -$X.XX   N trades   X.X% win rate
  Thu  (no data)
  Fri  YYYY-MM-DD   +$X.XX   N trades   X.X% win rate

── Direction Profitability ─────────────────────────────
  Long:   $X.XX total  (N trades, X.X% win rate, $X.XX avg)
  Short:  $X.XX total  (N trades, X.X% win rate, $X.XX avg)
  Edge:   Long / Short / Neutral

── Expectancy ──────────────────────────────────────────
  Per Trade:  +$X.XX  [positive = edge exists]
  Avg Win:    +$X.XX  |  Avg Loss: -$X.XX
  Win Rate:   X.X%  (N trades)

── Opening Range Activity ──────────────────────────────
  Days with OR trades:              N / N
  OR-heavy days (>3 OR trades):     N
  Drawdown concentrated in OR:      N days

── Discipline Metrics ──────────────────────────────────
  Chasing Detected:    N / N days
  Discipline Improved: Yes N | No N | N/A N

[If is_friday_or_complete:]
── Week Wrap ───────────────────────────────────────────
  WRAP_TEXT (wrapped at ~60 chars, indented 2 spaces)

════════════════════════════════════════════════════════
```

#### All-time mode output:

```
════════════════════════════════════════════════════════
  All-Time Trading Analysis — N sessions
════════════════════════════════════════════════════════

── All-Time Overview ───────────────────────────────────
  Sessions:      N  (W profitable / L unprofitable)
  Total P&L:     +$X.XX
  Total Trades:  N
  Avg Daily P&L: +$X.XX
  Best Day:      YYYY-MM-DD  +$X.XX
  Worst Day:     YYYY-MM-DD  -$X.XX

── Expectancy ──────────────────────────────────────────
  Per Trade:  +$X.XX  [positive = edge exists]
  Avg Win:    +$X.XX  |  Avg Loss: -$X.XX
  Win Rate:   X.X%  (N trades)

── Day-of-Week P&L ─────────────────────────────────────
  Mon  N sessions   $X.XX total   $X.XX avg/session
  Tue  N sessions   $X.XX total   $X.XX avg/session
  Wed  N sessions   $X.XX total   $X.XX avg/session
  Thu  N sessions   $X.XX total   $X.XX avg/session
  Fri  N sessions   $X.XX total   $X.XX avg/session

── Direction Profitability ─────────────────────────────
  Long:   $X.XX total  (N trades, X.X% win rate, $X.XX avg)
  Short:  $X.XX total  (N trades, X.X% win rate, $X.XX avg)
  Edge:   Long / Short / Neutral

── Opening Range Activity ──────────────────────────────
  Sessions with OR trades:          N / N
  OR-heavy sessions (>3 OR trades): N
  OR drawdown concentrated:         N sessions (X.X%)

── Discipline Trends ───────────────────────────────────
  Chasing rate:        N / N sessions (X.X%)
  Discipline Improved: Yes N | No N | N/A N

── Summary ─────────────────────────────────────────────
  WRAP_TEXT (wrapped at ~60 chars, indented 2 spaces)

════════════════════════════════════════════════════════
```

If `expectancy.error` is not null, replace the Expectancy section with:
```
── Expectancy ──────────────────────────────────────────
  Error computing expectancy: <error message>
```

---

### 5. Save artifact

**Ensure the output directory exists:**
```bash
mkdir -p artifacts/weekly_analysis
```

**Determine filename:**
- Weekly mode + `is_friday_or_complete`: use `WEEK_FRIDAY`.
- Weekly mode + incomplete: use the most recent date in `day_breakdown`.
- All-time mode: use `all-time-YYYY-MM-DD` where the date is today's date.

**Save** the formatted summary to `artifacts/weekly_analysis/<filename>.md`.

**Confirm:**
```
Artifact saved:
  artifacts/weekly_analysis/<filename>.md
```
