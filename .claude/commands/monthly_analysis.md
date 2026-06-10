# /monthly_analysis — Generate structured monthly trading analysis

Generates a structured monthly trading summary from saved daily JSON artifacts,
prints it to screen, and saves a `.md` to `artifacts/monthly_analysis/`.

Standalone command — **not** wired to `/daily_update`.

**Accepted flags (optional):**
- `--month YYYY-MM` — target month; defaults to current month if omitted.

---

## Steps

### 1. Parse arguments

Extract `--month` from the arguments passed to this command.

- If `--month` is provided, validate it matches `YYYY-MM` format. If invalid, stop:
  ```
  Error: --month must be in YYYY-MM format (e.g. --month 2026-03)
  ```
- If `--month` is absent, default to the current calendar month (today's year and month).

Store `TARGET_MONTH` (string, e.g. `2026-03`) for all subsequent steps.

---

### 2. Load artifacts and compute metrics (Python via Bash)

Run the following Python script via the Bash tool, substituting:
- `__TARGET_MONTH__` → `TARGET_MONTH`

Capture the output.

```python
import sys, json
import pandas as pd
from pathlib import Path
from datetime import date, timedelta

TARGET_MONTH  = "__TARGET_MONTH__"
ARTIFACTS_DIR = Path("artifacts/trading_analysis")
MONTHLY_DIR   = Path("artifacts/monthly_analysis")
JOURNAL_PATH  = "data/output/journal.xlsx"

# ── Determine month date range ────────────────────────────────────────────────
try:
    year, month = int(TARGET_MONTH[:4]), int(TARGET_MONTH[5:7])
except Exception:
    print(json.dumps({"error": f"Invalid month format: {TARGET_MONTH}"}))
    sys.exit(1)

# First and last day of month
first_day = date(year, month, 1)
if month == 12:
    last_day = date(year + 1, 1, 1) - timedelta(days=1)
else:
    last_day = date(year, month + 1, 1) - timedelta(days=1)

# ── Load daily JSON artifacts for this month ──────────────────────────────────
days = []
d = first_day
while d <= last_day:
    fpath = ARTIFACTS_DIR / f"{d.isoformat()}.json"
    if fpath.exists():
        try:
            data = json.loads(fpath.read_text())
            data["_date_obj"] = d.isoformat()
            days.append(data)
        except Exception as e:
            sys.stderr.write(f"Warning: could not parse {fpath}: {e}\n")
    d += timedelta(days=1)

if not days:
    print(json.dumps({"no_data": True, "month": TARGET_MONTH}))
    sys.exit(0)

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

# ── Core P&L metrics ──────────────────────────────────────────────────────────
all_pnls      = [d.get("net_pnl", 0.0) for d in days]
total_pnl     = round(sum(all_pnls), 2)
trade_count   = sum(
    d.get("long", {}).get("count", 0) + d.get("short", {}).get("count", 0)
    for d in days
)
win_days      = sum(1 for p in all_pnls if p > 0)
loss_days     = sum(1 for p in all_pnls if p <= 0)
best_day_idx  = all_pnls.index(max(all_pnls))
worst_day_idx = all_pnls.index(min(all_pnls))
best_day      = {"date": days[best_day_idx]["_date_obj"],  "pnl": round(max(all_pnls), 2)}
worst_day     = {"date": days[worst_day_idx]["_date_obj"], "pnl": round(min(all_pnls), 2)}
avg_daily_pnl = round(total_pnl / len(days), 2)

# ── Outlier-capped P&L (loss days floored at -$250) ───────────────────────────
cap = -250.0
capped_pnls    = [max(p, cap) for p in all_pnls]
capped_total   = round(sum(capped_pnls), 2)
cap_delta      = round(capped_total - total_pnl, 2)
days_above_cap = sum(1 for p in all_pnls if p < cap)

# ── Week-by-week breakdown ────────────────────────────────────────────────────
weeks = {}
for d in days:
    d_obj = date.fromisoformat(d["_date_obj"])
    iso_week = d_obj.isocalendar()[:2]  # (year, week)
    if iso_week not in weeks:
        weeks[iso_week] = {"dates": [], "pnl": 0.0, "trade_count": 0}
    weeks[iso_week]["dates"].append(d_obj)
    weeks[iso_week]["pnl"] = round(weeks[iso_week]["pnl"] + d.get("net_pnl", 0.0), 2)
    weeks[iso_week]["trade_count"] += (
        d.get("long", {}).get("count", 0) + d.get("short", {}).get("count", 0)
    )

week_breakdown = []
for iso_week, w in sorted(weeks.items()):
    iso_year, iso_wk = iso_week
    dates_sorted = sorted(w["dates"])
    # ISO week Monday
    iso_monday = date.fromisocalendar(iso_year, iso_wk, 1)
    iso_friday = date.fromisocalendar(iso_year, iso_wk, 5)
    week_breakdown.append({
        "iso_year":    iso_year,
        "iso_week":    iso_wk,
        "week_monday": iso_monday.isoformat(),
        "week_friday": iso_friday.isoformat(),
        "pnl":         w["pnl"],
        "days":        len(dates_sorted),
        "trade_count": w["trade_count"],
    })

# ── Discipline metrics ─────────────────────────────────────────────────────────
chasing_days                = sum(1 for d in days if (d.get("observations") or {}).get("chasing_detected", False))
or_drawdown_concentrated    = sum(1 for d in days if (d.get("opening_range") or {}).get("drawdown_concentrated", False))
discipline_yes              = sum(1 for d in days if (d.get("observations") or {}).get("discipline_improved", "N/A") == "Yes")
discipline_no               = sum(1 for d in days if (d.get("observations") or {}).get("discipline_improved", "N/A") == "No")
discipline_na               = sum(1 for d in days if (d.get("observations") or {}).get("discipline_improved", "N/A") == "N/A")

# ── Opening range P&L breakdown ───────────────────────────────────────────────
# Prefer or_total_loss from artifact (written by /daily_analysis after Option A).
# Fall back to journal query for days with old artifacts that predate this field.
or_loss_from_artifact = 0.0
days_needing_fallback = []
for d in days:
    or_block = d.get("opening_range") or {}
    if "or_total_loss" in or_block:
        or_loss_from_artifact += or_block["or_total_loss"]
    else:
        days_needing_fallback.append(d["_date_obj"])

or_gross_loss    = or_loss_from_artifact
or_gross_win     = 0.0
or_net_pnl       = 0.0
or_fallback_days = len(days_needing_fallback)

if days_needing_fallback:
    try:
        jdf = pd.read_excel(JOURNAL_PATH, sheet_name="trades_derived")
        jdf["open_timestamp"] = pd.to_datetime(jdf["open_timestamp"])
        for day_str in days_needing_fallback:
            d_obj      = date.fromisoformat(day_str)
            or_start_j = pd.Timestamp(day_str + " 06:30:00")
            or_end_j   = pd.Timestamp(day_str + " 07:00:00")
            or_day     = jdf[
                (jdf["open_timestamp"] >= or_start_j) &
                (jdf["open_timestamp"] <  or_end_j) &
                (jdf["open_timestamp"].dt.date == d_obj)
            ]
            pnls = or_day["net_pnl"].dropna()
            or_gross_loss += float(pnls[pnls < 0].sum())
            or_gross_win  += float(pnls[pnls > 0].sum())
    except Exception as e:
        sys.stderr.write(f"Warning: OR fallback journal query failed: {e}\n")

or_gross_loss = round(or_gross_loss, 2)
or_gross_win  = round(or_gross_win, 2)
or_net_pnl    = round(or_gross_loss + or_gross_win, 2)

# ── Expectancy (from journal — per-trade P&L) ─────────────────────────────────
expectancy_data = {"expectancy": 0.0, "avg_win": 0.0, "avg_loss": 0.0,
                   "win_rate": 0.0, "trade_count": 0, "error": None}
try:
    df = pd.read_excel(JOURNAL_PATH, sheet_name="trades_derived")
    df["open_timestamp"] = pd.to_datetime(df["open_timestamp"])
    df = df[df["avg_entry_price"].notna() & df["avg_exit_price"].notna()]
    session_dates = {date.fromisoformat(d["_date_obj"]) for d in days}
    trade_df = df[df["open_timestamp"].dt.date.isin(session_dates)]
    pnls    = trade_df["net_pnl"].dropna()
    winners = pnls[pnls > 0]
    losers  = pnls[pnls <= 0]
    n_total = len(pnls)
    if n_total > 0:
        wr    = len(winners) / n_total
        lr    = len(losers)  / n_total
        avg_w = round(float(winners.mean()), 2) if len(winners) > 0 else 0.0
        avg_l = round(float(losers.mean()),  2) if len(losers)  > 0 else 0.0
        exp   = round(wr * avg_w + lr * avg_l, 2)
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

# ── Prior month comparison ────────────────────────────────────────────────────
prior_month_data = None
prior_month_str  = ""
if month == 1:
    prior_year, prior_mon = year - 1, 12
else:
    prior_year, prior_mon = year, month - 1
prior_month_str = f"{prior_year:04d}-{prior_mon:02d}"
prior_path = MONTHLY_DIR / f"{prior_month_str}.md"
if prior_path.exists():
    try:
        text = prior_path.read_text()
        # Parse Total P&L line: "  Total P&L:     +$X.XX" or "-$X.XX"
        import re
        m_pnl = re.search(r"Total P&L:\s+([+-]?\$[\d,.]+)", text)
        m_avg = re.search(r"Avg Daily P&L:\s+([+-]?\$[\d,.]+)", text)
        m_chs = re.search(r"Chasing Detected:\s+(\d+)\s*/\s*(\d+)", text)
        prior_total = None
        prior_avg   = None
        prior_chase_rate = None
        if m_pnl:
            val = m_pnl.group(1).replace("$", "").replace(",", "")
            try: prior_total = float(val)
            except: pass
        if m_avg:
            val = m_avg.group(1).replace("$", "").replace(",", "")
            try: prior_avg = float(val)
            except: pass
        if m_chs:
            prior_chase_count = int(m_chs.group(1))
            prior_chase_total = int(m_chs.group(2))
        else:
            prior_chase_count = None
            prior_chase_total = None
        if prior_total is not None:
            prior_month_data = {
                "month":        prior_month_str,
                "total_pnl":    prior_total,
                "avg_daily":    prior_avg,
                "chase_count":  prior_chase_count,
                "chase_total":  prior_chase_total,
                "pnl_delta":    round(total_pnl - prior_total, 2),
                "avg_delta":    round(avg_daily_pnl - prior_avg, 2) if prior_avg is not None else None,
                "chase_delta":  (chasing_days - prior_chase_count) if prior_chase_count is not None else None,
            }
    except Exception as e:
        sys.stderr.write(f"Warning: could not parse prior month artifact {prior_path}: {e}\n")

# ── All-time monthly P&L ──────────────────────────────────────────────────────
monthly_pnl = []
try:
    mdf = pd.read_excel(JOURNAL_PATH, sheet_name="trades_derived")
    mdf["open_timestamp"] = pd.to_datetime(mdf["open_timestamp"])
    mdf["month"] = mdf["open_timestamp"].dt.to_period("M").astype(str)
    for month_key, grp in sorted(mdf.groupby("month")):
        monthly_pnl.append({
            "month": month_key,
            "pnl":   round(float(grp["net_pnl"].sum()), 2),
        })
except Exception as e:
    monthly_pnl = []  # omit section gracefully on error

# ── Assemble output ───────────────────────────────────────────────────────────
result = {
    "month":         TARGET_MONTH,
    "trading_days":  len(days),
    "total_pnl":     total_pnl,
    "trade_count":   trade_count,
    "win_days":      win_days,
    "loss_days":     loss_days,
    "best_day":      best_day,
    "worst_day":     worst_day,
    "avg_daily_pnl": avg_daily_pnl,
    "week_breakdown": week_breakdown,
    "outlier_cap": {
        "raw_pnl":        total_pnl,
        "capped_pnl":     capped_total,
        "delta":          cap_delta,
        "days_above_cap": days_above_cap,
    },
    "long":           long_agg,
    "short":          short_agg,
    "direction_edge": direction_edge,
    "expectancy":     expectancy_data,
    "discipline": {
        "chasing_days":                chasing_days,
        "total_days":                  len(days),
        "or_drawdown_concentrated":    or_drawdown_concentrated,
        "or_gross_loss":               or_gross_loss,
        "or_gross_win":                or_gross_win,
        "or_net_pnl":                  or_net_pnl,
        "or_fallback_days":            or_fallback_days,
        "discipline_yes":              discipline_yes,
        "discipline_no":               discipline_no,
        "discipline_na":               discipline_na,
    },
    "prior_month":    prior_month_data,
    "monthly_pnl":    monthly_pnl,
}

print(json.dumps(result, indent=2))
```

If the script outputs `{"no_data": true, ...}`, print:
```
No trading data found for TARGET_MONTH.
```
and stop.

If the script outputs `{"error": ...}`, print the error and stop.

Otherwise, parse the JSON output into a `metrics` object.

---

### 3. Generate month wrap (Claude reasoning)

Using all computed metrics, write a 2–3 sentence summary (`WRAP_TEXT`) covering:
1. **Key P&L pattern** — dominant P&L trend or behavioral pattern for the month.
2. **Biggest discipline issue** — the most problematic metric (chasing rate, OR drawdown
   concentration, discipline trend). State the specific count.
3. **One focus for next month** — single concrete behavioral target.

If `metrics.outlier_cap.delta > 200`, explicitly flag:
> ⚠ Outlier alert: one or more catastrophic loss days account for $DELTA of the gap between
> raw and capped P&L. Outlier removal significantly improves the picture.

Store as `WRAP_TEXT`.

---

### 4. Print formatted summary to screen

**All P&L values:** `+$X.XX` / `-$X.XX`. All percentages: `X.X%`.

```
════════════════════════════════════════════════════════
  Monthly Trading Analysis — TARGET_MONTH
════════════════════════════════════════════════════════

── Month Overview ──────────────────────────────────────
  Month:         TARGET_MONTH
  Trading Days:  N
  Total P&L:     +$X.XX
  Total Trades:  N
  Win Days:      N / N
  Best Day:      YYYY-MM-DD  +$X.XX
  Worst Day:     YYYY-MM-DD  -$X.XX
  Avg Daily P&L: +$X.XX

── Week-by-Week Breakdown ──────────────────────────────
  Week N  (MM/DD–MM/DD)   +$X.XX   N days   N trades
  Week N  (MM/DD–MM/DD)   -$X.XX   N days   N trades
  ...

── Outlier-Capped P&L (loss days floored at -$250) ─────
  Raw P&L:     -$X.XX
  Capped P&L:  -$X.XX
  Delta:        +$X.XX  [N day(s) above cap]

── Direction Profitability ─────────────────────────────
  Long:   $X.XX total  (N trades, X.X% win rate, $X.XX avg)
  Short:  $X.XX total  (N trades, X.X% win rate, $X.XX avg)
  Edge:   Long / Short / Neutral

── Expectancy ──────────────────────────────────────────
  Per Trade:  +$X.XX  [positive = edge exists]
  Avg Win:    +$X.XX  |  Avg Loss: -$X.XX
  Win Rate:   X.X%  (N trades)

── Opening Range Analysis (6:30–7:00 PST) ──────────────────
  OR Gross Loss:            -$X.XX
  OR Gross Win:             +$X.XX
  OR Net P&L:               -$X.XX
  OR Drawdown Concentrated: N / N days
  [If or_fallback_days > 0: "(N day(s) computed via journal fallback — re-run /daily_analysis to persist)"]

── Discipline Metrics ──────────────────────────────────
  Chasing Detected:         N / N days
  Discipline Improved:      Yes N | No N | N/A N

── vs Prior Month ──────────────────────────────────────
  [If prior artifact exists:]
  Prior Month P&L:    +$X.XX  (YYYY-MM)
  P&L Delta:          +$X.XX
  Avg Daily Delta:    +$X.XX
  Chasing Rate Delta: -N days
  [If no prior artifact:]
  (no prior month data)

── All-Time Monthly P&L ────────────────────────────────
  2026-01    -$1,285.67
  2026-02      -$171.74
  2026-03      +$193.71
  2026-04    +$1,143.37  ←
  [omit entire section if monthly_pnl list is empty]
  YTD (2026):   -$119.33

── Month Wrap ──────────────────────────────────────────
  WRAP_TEXT (wrapped at ~60 chars, indented 2 spaces)

════════════════════════════════════════════════════════
```

For the **All-Time Monthly P&L** section, use this Python snippet to render it:
```python
if metrics.get("monthly_pnl"):
    print("── All-Time Monthly P&L " + "─" * 36)
    current_year = TARGET_MONTH[:4]
    ytd = 0.0
    for row in metrics["monthly_pnl"]:
        marker = "  ←" if row["month"] == TARGET_MONTH else ""
        pnl = row["pnl"]
        sign = "+" if pnl >= 0 else ""
        print(f"  {row['month']}    {sign}${abs(pnl):,.2f}{marker}")
        if row["month"].startswith(current_year):
            ytd += pnl
    ytd = round(ytd, 2)
    ytd_sign = "+" if ytd >= 0 else ""
    print(f"  YTD ({current_year}):   {ytd_sign}${abs(ytd):,.2f}")
    print()
```

If `expectancy.error` is not null, replace the Expectancy section with:
```
── Expectancy ──────────────────────────────────────────
  Error computing expectancy: <error message>
```

For the Week-by-Week Breakdown, format each row as:
```
  Week N  (MM/DD–MM/DD)   +$X.XX   N days   N trades
```
Where `MM/DD–MM/DD` is the Monday and Friday of that ISO week (clipped to month boundaries
in display if the week spans multiple months). Show the ISO week number (sequential within
the month — Week 1, Week 2, etc.) not the ISO year-week number.

---

### 5. Save to `artifacts/monthly_analysis/TARGET_MONTH.md`

**Ensure the output directory exists:**
```bash
mkdir -p artifacts/monthly_analysis
```

**Save** the complete formatted summary to `artifacts/monthly_analysis/TARGET_MONTH.md`.

**Confirm:**
```
Artifact saved:
  artifacts/monthly_analysis/TARGET_MONTH.md
```
