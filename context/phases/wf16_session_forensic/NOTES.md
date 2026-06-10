# WF16 — Session Forensic Command

## Goal

Deliver a deep post-session analysis that goes beyond `/daily_analysis` metrics.
Where `/daily_analysis` answers "what happened", the forensic answers "exactly when
did it go wrong, why, and what would different rules have produced."

Run automatically via the daily pipeline and delivered to Telegram on significant
days (large loss or large gain). Available on-demand for any date via
`/session_forensic`.

---

## Scope

**New:**
- `.claude/commands/session_forensic.md` — slash command
- `scripts/session_forensic.py` — Python computation script (called by the command
  and by the pipeline)

**Modified:**
- `scripts/run_daily_pipeline.py` — call session_forensic after daily_analysis;
  conditionally append to Telegram payload

**Out of scope:** No changes to `domain/`, `adapters/`, `core_os/`, `schemas/`,
or any A-track files.

---

## Command Interface

```
/session_forensic [--date YYYY-MM-DD]
```

- `--date` defaults to today
- Saves to `artifacts/session_forensic/YYYY-MM-DD.md`
- Prints to screen
- Telegram-ready plain text, lines ≤ 60 chars

---

## Report Sections

### 1. Header
```
=== Session Forensic: YYYY-MM-DD ===
Net P&L: +$X.XX  (N trades)
Result: [Green / Red / Flat]
```

### 2. Intraday Timeline
Key inflection points — not every trade, just meaningful turns:
- Session open P&L
- Peak P&L (time + value)
- Session low P&L (time + value)
- Time breakdown crossed -$300 (if applicable)
- Final P&L

Format:
```
── Intraday Timeline ───────────────────────
  06:31  Session open
  07:04  Peak: +$92.34
  07:21  Drawdown begins
  07:27  Crossed -$300
  08:18  Session low: -$806.38
  12:51  Close: -$929.77
```

### 3. Hourly Window Breakdown
One row per hour traded:
```
── Hourly Breakdown ────────────────────────
  06:30-07:00  14 trades  -$165.59  W:2  L:12  oversized:2
  07:00-08:00  45 trades  -$440.00  W:16 L:29  oversized:13
  08:00-09:00  25 trades  -$192.95  W:9  L:16  oversized:3
  09:00-10:00  84 trades   +$76.30  W:42 L:42  oversized:2
  10:00-11:00  63 trades  +$100.97  W:32 L:31  oversized:3
  11:00-12:00  28 trades   -$85.21  W:14 L:14  oversized:3
  12:00-13:00  16 trades  -$223.29  W:3  L:13  oversized:2
```

### 4. Direction Split
```
── Direction Split ─────────────────────────
  LONG:   108 trades  +$62.42   win: 49/108
  SHORT:  167 trades  -$992.19  win: 69/167
  Verdict: Short bias destroyed the session.
```

### 5. Worst 5 Trades
```
── Worst 5 Trades ──────────────────────────
  07:21  SHORT  400sh*  -$239.57
  07:08  SHORT  300sh*  -$213.78
  07:49  SHORT  200sh*  -$93.54
  07:25  SHORT  300sh*  -$87.31
  08:18  SHORT  200sh*  -$77.95
  (* = FIFO-aggregated position, not single order)
```

Note: any trade with `total_quantity > 150` is annotated with `*` and the
footnote shown above, since these are FIFO aggregations of concurrent 100sh
orders, not intentional large orders.

### 6. Rule Simulations
What the day would have been under different discipline rules:

```
── Rule Simulations ────────────────────────
  Actual result:              -$929.77
  Stop at 10 trades (any):    -$83.61  (+$846 saved)
  Skip OR, stop at 10 after 7AM: -$20.35 (+$909 saved)
  Hard stop at -$300:         -$300.00  (+$629 saved)
```

Rules to always simulate:
1. **Stop at N trades** — use the user's stated trade limit (10 round trips).
   Configurable constant `TRADE_LIMIT = 10` in the script.
2. **Skip OR + stop at N after 7AM** — skip all pre-7AM trades, then stop at N.
3. **Hard stop at -$300** — stop when cumulative P&L first crosses -$300.
4. **Hard stop at -$500** — stop when cumulative P&L first crosses -$500.
5. **Quality filter** (only when A6 tags available for the session) —
   keep only trades where `decision_quality = "high_quality"` AND
   `setup_quality >= 4`. Show: trade count, net P&L, and delta vs actual.
   Format:
   ```
     Quality filter (dq=high + sq≥4): N trades  $X.XX  (delta: +$X.XX)
   ```
   If 0 trades pass the filter, show: `Quality filter: 0 trades met criteria`.
   Omit this row entirely when tag data is unavailable for the session.

If a simulation result equals the actual (rule never triggered), note:
`"Rule not triggered — session ended before limit."`

### 7. Tag Summary (A6 tags — shown only if available)

Only rendered if `auction_state` column is populated in `trades_derived` (requires A6).
Compares tag distribution on losing trades vs winning trades for the session.
If all tag columns are empty for the date (no bar data), omit this section entirely
with no placeholder text.

```
── Tag Summary ─────────────────────────────
  Decision Quality:
    high_quality:   N trades  (X% of session)
    medium_quality: N trades  (X%)
    low_quality:    N trades  (X%)

  Location — losing trades:
    mid_range:      N  (X% of losses)
    vwap:           N
    range_high/low: N
    breakout:       N
    [omit if mid_range < 30% of losses]

  Setup Quality — per-criterion breakdown:
    Show counts across all session trades for each criterion:

    Criterion              Pass   Fail
    ─────────────────────────────────
    Location (not mid)      N      N
    Structure (clear)       N      N
    Acceptance/Rejection    N      N
    Range Potential ≥0.5%   N      N   [requires vwap_at_entry > 0]
    Volatility (not bal)    N      N
    VWAP Alignment          N      N

    Derive each criterion from stored columns:
    1. Location:    location_tag not in ("mid_range", "")
    2. Structure:   market_state in ("trend", "compression", "expansion")
    3. Acceptance:  acceptance_type in ("acceptance", "rejection", "failed_breakout")
    4. Range pot.:  vwap_at_entry > 0 AND abs(avg_entry_price - vwap_at_entry) / vwap_at_entry >= 0.005
    5. Volatility:  market_state not in ("balance", "unclear", "")
    6. VWAP align:  vwap_condition not in ("extended_above", "extended_below", "")

    After the table, show:
    Winners avg score: X.X  |  Losers avg score: X.X

  Rule Violations:
    trade_allowed=N: N trades  P&L=$X.XX
    [omit if 0 violations]
```

On red days, observations should reference tag data directly:
e.g. "73% of losing trades were low_quality; 68% were in mid_range."
On green days: "high_quality trades averaged +$X.XX vs low_quality at -$X.XX."

### 8. Claude Observations (2-3 sentences)
Generated by the LLM from the computed data. Tone and focus depend on result:

**Red day (net_pnl < -200):**
- The single moment the day was decided (peak → breakdown, specific time)
- The primary behavioral violation (sizing, direction, overtrading, chasing)
- One concrete rule to enforce tomorrow

**Green day (net_pnl > +200):**
- What specifically produced the gain (which hour, which direction, what behavior)
- What you did right that is repeatable (e.g. "stopped adding after 3 wins",
  "stayed short the entire mid-day trend", "honored the 10-trade limit")
- One specific behavior to carry into tomorrow's session

**Flat day (-200 to +200):**
- What the data shows about the session (dominant pattern, missed opportunity,
  or disciplined small loss)
- One observation worth noting

```
── Observations ────────────────────────────
  [2-3 sentences, lines ≤ 60 chars]
```

---

## Telegram Delivery (Pipeline Integration)

In `run_daily_pipeline.py`, after generating `/daily_analysis`:

```python
# Threshold: auto-send forensic if big gain or big loss
FORENSIC_THRESHOLD = 200.0  # abs(net_pnl) >= this value

if abs(net_pnl) >= FORENSIC_THRESHOLD:
    run session_forensic for today
    append forensic text to Telegram payload (after daily analysis)
else:
    # available on-demand only; not sent to Telegram
    pass
```

The Telegram message becomes:
1. Daily analysis (always)
2. Session forensic (if |P&L| >= $200)
3. Morning report for tomorrow (always)

Separated by a clear divider:
```
────────────────────────────────────────────
SESSION FORENSIC
────────────────────────────────────────────
```

---

## Script: `scripts/session_forensic.py`

Called by both the slash command and the pipeline.

```python
def run_session_forensic(target_date: date, journal_path: Path, output_dir: Path) -> str:
    """Compute and return forensic report text. Also saves to output_dir/YYYY-MM-DD.md.
    Returns the report text for Telegram delivery."""
```

Internal helpers:
- `_load_trades(target_date, journal_path) -> pd.DataFrame`
- `_intraday_timeline(trades_df) -> dict`  — peak, low, breakdown crossings
- `_hourly_breakdown(trades_df) -> list[dict]`
- `_direction_split(trades_df) -> dict`
- `_worst_trades(trades_df, n=5) -> list[dict]`
- `_simulate_stop_at_n(trades_df, n: int) -> float`
- `_simulate_skip_or_stop_at_n(trades_df, n: int) -> float`
- `_simulate_hard_stop(trades_df, threshold: float) -> float`

Fail-open: if journal unavailable or no trades for date, print:
```
No trades found for YYYY-MM-DD.
```

---

## Artifact

Saved to `artifacts/session_forensic/YYYY-MM-DD.md` after every run.
Directory created if not exists (fail-open).

---

## Constants (configurable at top of script)

```python
TRADE_LIMIT = 10          # user's stated max round trips per session
OR_END_TIME = "07:00"     # opening range end (PST)
OVERSIZE_THRESHOLD = 150  # shares — trades above this get FIFO footnote
FORENSIC_THRESHOLD = 200  # abs(net_pnl) — pipeline auto-send trigger
HARD_STOP_1 = -300.0      # first hard stop simulation
HARD_STOP_2 = -500.0      # second hard stop simulation
```

---

## Acceptance Criteria

- [ ] `/session_forensic` runs for any date with trades in journal
- [ ] Intraday timeline shows peak, session low, and -$300 crossing (if applicable)
- [ ] Hourly breakdown covers all hours with trades
- [ ] Direction split verdict generated correctly
- [ ] Worst 5 trades ranked correctly; oversized annotated with `*` footnote
- [ ] All 4 rule simulations computed correctly
- [ ] `Stop at N trades` simulation uses `TRADE_LIMIT = 10`
- [ ] Hard stop simulation: stops at first trade where cumulative crosses threshold
- [ ] Quality filter simulation (dq=high + sq≥4) shown when tags available; omitted when not
- [ ] Tag summary shown when A6 tags populated; omitted gracefully when empty
- [ ] Tag summary references decision_quality, location_tag (losing trades), setup_quality avg, trade_allowed violations
- [ ] Observations reference tag data on significant days
- [ ] Claude observations generated (2-3 sentences, ≤ 60 chars/line)
- [ ] Artifact saved to `artifacts/session_forensic/YYYY-MM-DD.md`
- [ ] Pipeline auto-sends forensic to Telegram when `abs(net_pnl) >= 200`
- [ ] Pipeline skips forensic Telegram delivery when `abs(net_pnl) < 200`
- [ ] No trades for date → graceful fail-open message, no crash
- [ ] WF-track only: no changes to `domain/`, `adapters/`, `core_os/`, `schemas/`

---

## Commit Plan

1. `feat(wf16): add session_forensic.py computation script`
2. `feat(wf16): add /session_forensic slash command`
3. `feat(wf16): wire session_forensic into run_daily_pipeline with threshold trigger`
4. `docs: career docs and COMPLETE for WF16`

---

## Autonomous Execution Sequence

1. Branch already created: `feature/phase-wf16-session-forensic`
2. Run in native Terminal.app:
   `python scripts/run_phase.py wf16 session-forensic --spec-file context/phases/wf16_session_forensic/NOTES.md`
3. Agent implements, career docs, COMPLETE, /pr, push, `gh pr create`
4. **Human:** review PR on GitHub and click Merge
5. `/promote` → merge promotion PR → `/promote_done`
