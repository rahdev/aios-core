# WF14 — Monthly Analysis All-Time P&L Table

## Goal

Add an "All-Time Monthly P&L" section to the `/monthly_analysis` command output.
The section shows net P&L for every month in the journal, matching the format the user
sees in the journal dashboard. This appears in the screen output, saved `.md` artifact,
and Telegram delivery.

## Scope (WF-track — command file only)

**One file:** `.claude/commands/monthly_analysis.md`

No changes to `domain/`, `adapters/`, `core_os/`, `schemas/`, or `scripts/`.

---

## Implementation

### Step 1: Add to the Step 2 Python computation block

After the existing metrics are computed, add a new block that reads `trades_derived`
from `data/output/journal.xlsx` grouped by calendar month. This is the same source the
dashboard uses — it shows ALL months with trading data and recalculates live on every run.

```python
# ── All-time monthly P&L ──────────────────────────────────────────────────────
monthly_pnl = []
try:
    mdf = pd.read_excel(JOURNAL_PATH, sheet_name="trades_derived")
    mdf["open_timestamp"] = pd.to_datetime(mdf["open_timestamp"])
    mdf["month"] = mdf["open_timestamp"].dt.to_period("M").astype(str)
    for month, grp in sorted(mdf.groupby("month")):
        monthly_pnl.append({
            "month": month,
            "pnl":   round(float(grp["net_pnl"].sum()), 2),
        })
except Exception as e:
    monthly_pnl = []  # omit section gracefully on error
```

Add `"monthly_pnl": monthly_pnl` to the `result` dict before `print(json.dumps(result))`.

### Step 2: Add section to Step 4 printed output

Insert the new section between "vs Prior Month" and "Month Wrap":

```
── All-Time Monthly P&L ────────────────────────────────────
  2026-01    -$1,285.67
  2026-02      -$171.74
  2026-03      +$193.71
  2026-04    +$1,143.37  ←
```

Formatting rules:
- P&L column right-aligned at a fixed width (sign + $ + value)
- Current month (TARGET_MONTH) gets `  ←` suffix
- If `monthly_pnl` list is empty, omit the section entirely (no header printed)

Python formatting snippet to use:
```python
if metrics.get("monthly_pnl"):
    print("── All-Time Monthly P&L " + "─" * 36)
    for row in metrics["monthly_pnl"]:
        marker = "  ←" if row["month"] == TARGET_MONTH else ""
        pnl = row["pnl"]
        sign = "+" if pnl >= 0 else ""
        print(f"  {row['month']}    {sign}${abs(pnl):,.2f}{marker}")
    print()
```

### Step 3: Saved artifact

The saved `.md` file is the formatted text printed to screen — since the section is
added to the print output in Step 4, it is automatically included in the artifact
saved to `artifacts/monthly_analysis/TARGET_MONTH.md`.

---

## Acceptance Criteria

- [ ] "All-Time Monthly P&L" section appears in `/monthly_analysis` output
- [ ] Values calculated from `trades_derived` grouped by month (same as dashboard)
- [ ] Current month row has `←` marker
- [ ] Section included in saved `artifacts/monthly_analysis/2026-04.md`
- [ ] Section omitted gracefully if data unavailable (no crash)
- [ ] All existing tests pass
- [ ] Career docs updated (5 files)
- [ ] Phase marked COMPLETE in `context/project_status.md`

---

## Commit Plan

1. `feat(wf14): add all-time monthly P&L table to /monthly_analysis output`
2. `docs: career docs and COMPLETE for WF14`
