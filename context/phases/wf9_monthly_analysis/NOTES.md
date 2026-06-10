# WF9 — /monthly_analysis Command

## Phase ID: WF9
## Branch: feature/phase-wf9-monthly-analysis
## Track: WF (docs/scripts only — no domain/adapter/schema/core_os changes)

## Objective

Add `/monthly_analysis` command to complete the daily→weekly→monthly intelligence hierarchy.
Monthly P&L tracking is the primary unit for measuring progress toward steady income.

## New file to create

`.claude/commands/monthly_analysis.md`

## Output artifact

`artifacts/monthly_analysis/YYYY-MM.md`

## Invocation

`/monthly_analysis [--month YYYY-MM]` — defaults to current month

---

## Command Steps (implement exactly as specified)

### Step 1 — Parse `--month YYYY-MM`
Default to current month. Fail with clear error if invalid.

### Step 2 — Load artifacts and compute metrics (Python via Bash)

Compute from daily JSON artifacts in `artifacts/trading_analysis/`:
- `total_pnl`, `trade_count`, `trading_days`, `win_days`, `loss_days`, `avg_daily_pnl`, `best_day`, `worst_day`
- Long/short aggregation (same fields as weekly_analysis)
- `direction_edge` (±$10 threshold: "Long" / "Short" / "Neutral")
- `expectancy` from `journal.xlsx` trades_derived (same logic as weekly_analysis — per-trade P&L)
- **Week-by-week breakdown** — group by ISO week; each week's P&L, days, trades
- **Outlier-capped P&L** — loss days floored at -$250; show raw vs capped vs delta
- **Discipline metrics** — chasing_days, discipline yes/no/na, or_drawdown_concentrated_days
- **Prior month comparison** — parse prior `artifacts/monthly_analysis/YYYY-MM.md` if it exists;
  show P&L delta, avg daily delta, chasing rate delta; print "(no prior month data)" when not found

### Step 3 — Generate month wrap (Claude reasoning)
2–3 sentences: key P&L pattern, biggest discipline issue with count, one focus for next month.
Explicitly flag if outlier-capped P&L is >$200 better than raw (indicates one catastrophic day).

### Step 4 — Print formatted summary (same box-drawing style as /weekly_analysis)

```
════════════════════════════════════════════════════════
  Monthly Trading Analysis — YYYY-MM
════════════════════════════════════════════════════════

── Month Overview ──────────────────────────────────────
  Month:         YYYY-MM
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

── Discipline Metrics ──────────────────────────────────
  Chasing Detected:         N / N days
  OR Drawdown Concentrated: N days
  Discipline Improved:      Yes N | No N | N/A N

── vs Prior Month ──────────────────────────────────────
  [If prior artifact exists:]
  Prior Month P&L:    +$X.XX  (YYYY-MM)
  P&L Delta:          +$X.XX
  Avg Daily Delta:    +$X.XX
  Chasing Rate Delta: -N days
  [If no prior artifact:]
  (no prior month data)

── Month Wrap ──────────────────────────────────────────
  <WRAP_TEXT wrapped at ~60 chars, indented 2 spaces>

════════════════════════════════════════════════════════
```

### Step 5 — Save to `artifacts/monthly_analysis/YYYY-MM.md`

---

## Acceptance Criteria

- [ ] `/monthly_analysis` (no args) runs; uses current month
- [ ] `/monthly_analysis --month 2026-03` produces correct output for March 2026
- [ ] Outlier-capped P&L computed correctly (loss days floored at -$250)
- [ ] Week-by-week breakdown shows correct ISO week groupings
- [ ] Prior month comparison renders when prior artifact exists; "(no prior month data)" when not
- [ ] `artifacts/monthly_analysis/YYYY-MM.md` saved after each run
- [ ] Career docs updated (5 files)
- [ ] Phase marked COMPLETE in `context/project_status.md`

---

## Autonomous Execution Sequence

1. `git checkout develop && git pull && git checkout -b feature/phase-wf9-monthly-analysis`
2. Write `.claude/commands/monthly_analysis.md` — commit: `feat(wf9): add /monthly_analysis command`
3. Run `/phase_close`
4. Push branch; run `gh pr create --base integration --head feature/phase-wf9-monthly-analysis --title "feat: WF9 – /monthly_analysis command" --body-file artifacts/pr_prepare/pr_draft.md`
5. Write log to `artifacts/phase_runs/wf9_monthly_analysis.log` (see log format below)

---

## Log Format

```
[WF9] Started: YYYY-MM-DD HH:MM:SS
[WF9] Step 1: git checkout develop && pull — OK
[WF9] Step 2: git checkout -b feature/phase-wf9-monthly-analysis — OK
[WF9] Step 3: Write .claude/commands/monthly_analysis.md — OK
[WF9] Step 4: commit feat(wf9) — OK (sha: xxxxxxx)
[WF9] Step 5: /phase_close — OK
        career docs committed (sha: xxxxxxx)
        COMPLETE heading committed (sha: xxxxxxx)
        AC checkboxes committed (sha: xxxxxxx)
        branch pushed to origin
[WF9] Step 6: gh pr create — OK
        PR URL: https://github.com/...
[WF9] COMPLETE: YYYY-MM-DD HH:MM:SS
```

On failure:
```
[WF9] FAILED at Step N: <error message>
[WF9] Stopped. No further steps executed.
```
