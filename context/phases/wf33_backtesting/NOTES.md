# WF33 — Backtesting Framework

## Context

WF31 computes price levels. WF32 generates a daily trade plan with 3 ranked
setups. WF34 (next) will monitor those plan zones and fire Telegram alerts.
Before building WF34, we need to validate that the plan-zone approach delivers
the expected P&L. WF33 provides the tools to do that — both against historical
levels data and against actual Claude-generated trade plans.

The 2-week rough backtest showed $3,500 profit, 67% win rate, 4:1 R/R at
100 shares. WF33 formalizes this into a repeatable, configurable tool so any
strategy parameter change (stop size, target, zone proximity) can be validated
before going live.

---

## Two Scripts

### 1. `scripts/backtest_levels.py` — Levels-based backtest

Uses the `levels` table + `bars` table. No trade plan required — simulates
price reaching tradeable zones with configurable direction logic.

```bash
python scripts/backtest_levels.py \
  --symbol TSLA \
  --start 2026-05-01 \
  --end 2026-05-18 \
  --shares 100 \
  --target 10.0 \
  --stop 2.5 \
  --proximity-pct 0.003 \
  --min-room 10.0
```

Parameters:
- `--symbol` — ticker (default: TSLA)
- `--start` / `--end` — date range
- `--shares` — position size (default: 100)
- `--target` — profit target in points (default: 10.0)
- `--stop` — stop loss in points (default: 2.5)
- `--proximity-pct` — zone buffer % (default: 0.003 = 0.3%)
- `--min-room` — minimum points to next level required (default: 10.0)
- `

Direction logic:
- If room to upside >= room to downside → LONG (entry at zone, targeting upside)
- Otherwise → SHORT (entry at zone, targeting downside)

One trade per day maximum (first qualifying zone touched).

Output:
```
Date         Outcome      Direction    P&L      Notes
2026-05-08   WIN          LONG @ PDH   $+1000   up=15.4 dn=13.7
2026-05-09   LOSS         SHORT @ PDH  $-250    ...
...
Total P&L:  $+3,500
Wins: 4  Losses: 2  No trade: 2  Win rate: 67%
Expectancy: $+583/trade  Max drawdown: $-500
```

Save output to `artifacts/backtest/levels_YYYYMMDD_HHMMSS.txt`.

---

### 2. `scripts/backtest_trade_plan.py` — Plan-based backtest

Uses the `trade_plans` table + `bars` table. Only runs for dates where a trade
plan exists. Uses Claude-generated setup zones (zone_low/zone_high) and
directions — more accurate than the levels-only simulation.

```bash
python scripts/backtest_trade_plan.py \
  --symbol TSLA \
  --start 2026-05-15 \
  --shares 100 \
  --target 10.0 \
  --stop 2.5 \
  --proximity-pct 0.003
```

For each date with a trade plan:
1. Load setups from trade_plans (PRIMARY/SECONDARY/TERTIARY)
2. Filter setups where (target_1 - entry >= 10pts OR entry - target_1 >= 10pts)
3. Check if bars show price entering any setup zone during session
4. Simulate: entry at zone touch, exit at +10pts or -2.5pts
5. One trade per day (PRIMARY setup first, then SECONDARY, then TERTIARY)

Output same format as backtest_levels.py.
Save to `artifacts/backtest/trade_plan_YYYYMMDD_HHMMSS.txt`.

---

## Shared Output Stats

Both scripts output:
- Daily P&L table (date, outcome, direction, level/setup, P&L, notes)
- Summary: total P&L, wins, losses, no-trade days, win rate, expectancy per trade
- Max single-day loss, max consecutive losses, max drawdown
- Timestamp in filename so reruns don't overwrite prior results

---

## Files to Create/Modify

- `scripts/backtest_levels.py` — new
- `scripts/backtest_trade_plan.py` — new
- `artifacts/backtest/` — output directory (gitignored)
- `tests/scripts/test_backtest_levels.py` — new (unit tests for core simulation logic)
- `context/project_status.md` — WF33 section + backlog update
- 5 career docs

---

## Acceptance Criteria

- [ ] `backtest_levels.py` reads levels + bars, simulates 1 trade/day, outputs P&L table
- [ ] `backtest_trade_plan.py` reads trade_plans + bars, simulates against actual plan setups
- [ ] Both scripts accept `--start` / `--end` date range
- [ ] Both scripts accept `--shares`, `--target`, `--stop`, `--proximity-pct` parameters
- [ ] `--min-room` filters setups without enough points to next level
- [ ] Output saved to `artifacts/backtest/` with timestamped filename
- [ ] Summary includes: total P&L, win rate, expectancy, max drawdown
- [ ] `artifacts/backtest/` added to `.gitignore`
- [ ] `pytest -q` passes
- [ ] Career docs updated (5 files)
- [ ] System Architecture section updated in project_status.md

---

## Autonomous Execution Sequence

1. `git checkout develop && git pull && git checkout -b feature/phase-wf33-backtesting` ← DONE
2. Write spec → `python scripts/run_phase.py WF33 backtesting --spec-file context/phases/wf33_backtesting/NOTES.md` on Mini in tmux
3. Agent autonomously: implements, tests, career docs, COMPLETE, /pr, push, `gh pr create`
4. **Human:** review PR on GitHub and click Merge
5. `/promote` (integration→develop PR, feature branch deleted)
6. **Human:** merge promotion PR on GitHub
7. `/promote_done` (git checkout develop && git pull && pytest -q)
