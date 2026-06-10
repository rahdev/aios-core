# A6 — Tagging, Rule Compliance & Decision Quality

## Goal

Auto-compute classification tags for every trade in `trades_derived` using
intraday bar data and derived context.

Expanded goal:
- Capture auction structure, location, and behavior
- Measure decision quality vs execution quality
- Enforce discipline through data

Enable answering:
- Where do I actually make money?
- Which environments kill me?
- Am I following my system or drifting?

---

## Scope

**New:**
- `domain/trading/journal/tag_engine.py` — all tag computation logic
- `tests/domain/trading/journal/test_tag_engine.py` — unit tests

**Modified:**
- `domain/trading/journal/models.py` — add 14 tag fields + MAE/MFE to Trade
- `adapters/broker/tos/trade_export.py` — extend to columns 15–30; snapshot preservation
- `scripts/journal_derive_trades.py` — call tag_engine after FIFO, before export

**Out of scope:** No changes to `core_os/`, `schemas/`, `adapters/broker/schwab/`,
or any WF-track files.

---

## Data Model

Add to Trade dataclass (all optional, defaults shown):

```python
# Core tags (auto-computed)
auction_state: str = ""
setup_tag: str = ""
trade_allowed: str = ""
location_tag: str = ""
market_state: str = ""
acceptance_type: str = ""
setup_quality: int = 0
vwap_condition: str = ""
entry_type: str = ""
decision_quality: str = ""
mae: float = 0.0   # Maximum Adverse Excursion ($)
mfe: float = 0.0   # Maximum Favorable Excursion ($)

# Manual only (never overwritten by pipeline)
execution_quality: str = ""   # 1–5 rating
mistake_tag: str = ""         # see definitions below
```

---

## Tag Definitions

### CORE TAGS

#### `auction_state` (auto, timestamp bucketing)
- `opening`  — open_timestamp 06:30–07:00 PST
- `mid_day`  — open_timestamp 07:00–12:30 PST
- `closing`  — open_timestamp 12:30–13:00 PST
- `""` — outside those windows

Trade timestamps are naive PST — compare directly.

#### `setup_tag` (auto, computed vs bar data)
Priority order — first match wins:

1. **ORB** — entry within 06:30–07:00; entry price breaks above (LONG) or below
   (SHORT) the high/low of the first 5-min candle (06:30–06:35)
2. **ORB_trap** — ORB breakout occurred (price breached ORB high or low), but
   price reversed back through that level within 5 bars; entry is in the opposite
   direction of the failed breakout (SHORT after failed ORB high break, LONG after
   failed ORB low break)
3. **VWAP_reclaim** — entry after 07:00; entry price crosses VWAP (cumulative
   volume-weighted avg of all candles up to entry time)
4. **momentum** — 3 consecutive higher closes before entry (LONG) or 3 consecutive
   lower closes before entry (SHORT)
5. **countertrend** — everything else

If bar file missing or unreadable: `setup_tag = ""` (fail-open, no crash).

#### `trade_allowed` (auto, rule compliance)
`"Y"` if ALL rules pass, `"N"` if any rule fails:
1. `max_abs_position <= 150` shares (oversize guard)
2. No same-direction entry within 60 seconds after a prior losing trade in the
   same session (chasing guard):
   - "same direction" = same action (LONG or SHORT)
   - "same session" = same calendar date (PST)
   - "prior losing trade" = a closed trade on the same date with `net_pnl < 0`
   - computed from trades sorted by `open_timestamp` ascending

#### `location_tag` (auto, computed vs bar data)
Where was price relative to key levels at entry? **Priority order — first match wins:**
1. `breakout`           — entry price above prior session high or below prior session low
2. `extension_from_vwap` — entry price > 1.5% away from VWAP
3. `range_high`         — entry within 0.1% of session high (rolling high of all bars so far)
4. `range_low`          — entry within 0.1% of session low
5. `vwap`               — entry within 0.15% of VWAP at entry time
6. `mid_range`          — everything else (the danger zone)

#### `market_state` (auto, computed from recent bar pattern)
State of the market at entry time (up to last 10 candles before entry):
- `trend`        — 7+ of 10 bars directional (higher highs+lows or lower highs+lows);
                   if fewer than 10 bars available, require 70%+ of available bars
- `balance`      — high-low range of all available bars < 0.3% of the midpoint price
- `compression`  — bar ranges shrinking for 3+ consecutive bars (each bar's range
                   strictly less than the prior bar's range)
- `expansion`    — bar ranges growing for 3+ consecutive bars (each bar's range
                   strictly greater than the prior bar's range)
- `unclear`      — fewer than 3 bars available, or does not fit above patterns

#### `acceptance_type` (auto, computed from bar data)
How did price behave at the key level identified by `location_tag` before entry?
The "key level" is the specific price that triggered `location_tag`:
- `range_high` → session rolling high; `range_low` → session rolling low
- `vwap` → VWAP value at entry time; `breakout` → prior session high or low
- `extension_from_vwap` / `mid_range` → use VWAP as the reference level

Behavior classifications:
- `acceptance`       — price spent 2+ bars at or through the level (holding)
- `rejection`        — price touched the level and immediately reversed (1 bar)
- `failed_breakout`  — price broke level, then returned through it within 3 bars
- `unclear`          — insufficient data, ambiguous, or fewer than 2 bars available

#### `setup_quality` (auto, 0–6 score)
One point for each auto-detectable criterion:
1. **Meaningful location** — `location_tag` not `mid_range`
2. **Clear structure** — `market_state` in (`trend`, `compression`, `expansion`)
3. **Clear acceptance/rejection** — `acceptance_type` in (`acceptance`, `rejection`,
   `failed_breakout`)
4. **Sufficient range potential** — distance from entry to VWAP >= 0.5%
5. **Valid volatility condition** — `market_state` not `balance` or `unclear`
6. **VWAP alignment** — `vwap_condition` not in (`extended_above`, `extended_below`)

Note: All 6 criteria are auto-derived. No manual entry needed. If bars unavailable,
`setup_quality = 0`.

#### `vwap_condition` (auto)
Price position relative to VWAP at entry:
- `at_vwap`        — within 0.1% of VWAP
- `above_vwap`     — within 0.1%–0.5% above
- `below_vwap`     — within 0.1%–0.5% below
- `extended_above` — > 0.5% above VWAP
- `extended_below` — > 0.5% below VWAP

#### `entry_type` (auto)
Computed from the 3 candles immediately before entry:
- `initiative` — entry in the same direction as the last 3-bar momentum:
  LONG with 3 consecutive higher closes, OR SHORT with 3 consecutive lower closes;
  also `initiative` if `location_tag = "breakout"`.
- `pullback`   — at least 1 of the last 3 bars moved against the trade direction
  (a retracement bar) before entry resumed in the trade direction.
- `""`         — bars unavailable or ambiguous (< 3 bars before entry).

#### `decision_quality` (auto, derived from other tags)
Composite classification (setup_quality is now 0–6):
- `high_quality`   — `setup_quality >= 5` AND `trade_allowed = "Y"` AND
                     `location_tag != "mid_range"` AND `acceptance_type != "unclear"`
- `medium_quality` — `setup_quality in (3, 4)` AND not otherwise `low_quality`
- `low_quality`    — `setup_quality <= 2` OR `trade_allowed = "N"` OR
                     `location_tag = "mid_range"` OR `acceptance_type = "unclear"`

Note: `low_quality` conditions are checked first (any one triggers it), then
`high_quality`, then `medium_quality` as the fallback.

#### `mae` (auto, Maximum Adverse Excursion in $)
Worst unrealized loss during the trade's holding period, computed from 1-min bars:
- LONG:  `(entry_price - min(bar_lows during [open_ts, close_ts])) * qty`
- SHORT: `(max(bar_highs during [open_ts, close_ts]) - entry_price) * qty`
- If bars unavailable: `0.0`

#### `mfe` (auto, Maximum Favorable Excursion in $)
Best unrealized gain during the trade's holding period:
- LONG:  `(max(bar_highs during [open_ts, close_ts]) - entry_price) * qty`
- SHORT: `(entry_price - min(bar_lows during [open_ts, close_ts])) * qty`
- If bars unavailable: `0.0`

### MANUAL-ONLY TAGS (preserved across runs, never overwritten)

#### `execution_quality` (manual, 1–5)
Post-session rating of entry/exit execution. Never written by pipeline.

#### `mistake_tag` (manual, preserved)
Categorical label for what went wrong. Never written by pipeline.
Valid values:
- `chasing`
- `middle_of_range`
- `no_confirmation`
- `early_entry`
- `late_entry`
- `overtrading`
- `revenge_trade`
- `countertrend_without_signal`
- `ignored_vwap_extension`
- `traded_unclear_structure`
- `""` (no mistake)

---

## Tag Engine Implementation

### `domain/trading/journal/tag_engine.py`

```python
def compute_tags(trades: List[Trade], market_data_dir: Path) -> List[Trade]:
    """Compute all auto tags. Never touches execution_quality or mistake_tag.
    Returns new list of Trade objects with tags populated."""
```

Internal helpers:
- `_auction_state(ts: datetime) -> str`
- `_load_bars(date: date, symbol: str, market_data_dir: Path) -> list[dict] | None`
  - File path: `market_data_dir / date.isoformat() / f"{symbol}_1min.json"`
    (e.g. `artifacts/market_data/2026-04-02/TSLA_1min.json`)
  - File structure: `{"symbol": str, "empty": bool, "candles": [...]}`
  - Each candle: `{"open": float, "high": float, "low": float, "close": float,
    "volume": int, "datetime": int}`  ← epoch milliseconds UTC
  - Convert datetime: `ts = datetime.utcfromtimestamp(candle["datetime"] / 1000) - timedelta(hours=8)`
    (naive PST, consistent with trade timestamps)
  - If file missing, unreadable, or `empty == True`: return `None`
- `_compute_vwap(candles: list, up_to: datetime) -> float | None`
- `_orb_levels(candles: list) -> tuple[float, float] | None`  # (orb_high, orb_low)
- `_setup_tag(trade: Trade, candles: list | None) -> str`
- `_location_tag(trade: Trade, candles: list | None) -> str`
- `_market_state(candles_before_entry: list) -> str`
- `_acceptance_type(trade: Trade, candles: list | None) -> str`
- `_setup_quality(location: str, market: str, acceptance: str, trade: Trade, vwap: float | None) -> int`
- `_vwap_condition(entry_price: float, vwap: float | None) -> str`
- `_entry_type(trade: Trade, candles: list | None) -> str`
- `_decision_quality(sq: int, allowed: str, location: str, acceptance: str) -> str`
- `_trade_allowed(trade: Trade, session_trades: list[Trade]) -> str`
- `_mae_mfe(trade: Trade, candles: list | None) -> tuple[float, float]`

---

## Export Extension

### `adapters/broker/tos/trade_export.py`

Add to `EXPECTED_HEADERS` (columns 15–28, 1-based):
```
auction_state, setup_tag, trade_allowed, execution_quality,
location_tag, market_state, acceptance_type, setup_quality,
vwap_condition, entry_type, mistake_tag, decision_quality,
mae, mfe
```

Column constants:
```python
COL_AUCTION_STATE    = 15
COL_SETUP_TAG        = 16
COL_TRADE_ALLOWED    = 17
COL_EXEC_QUALITY     = 18
COL_LOCATION_TAG     = 19
COL_MARKET_STATE     = 20
COL_ACCEPTANCE_TYPE  = 21
COL_SETUP_QUALITY    = 22
COL_VWAP_CONDITION   = 23
COL_ENTRY_TYPE       = 24
COL_MISTAKE_TAG      = 25
COL_DECISION_QUALITY = 26
COL_MAE              = 27
COL_MFE              = 28
```

### Tag Preservation (snapshot-before-clear)

Before `export_trades()` clears rows, snapshot manual fields by `trade_id`:
```python
preserved = {}
for row in ws.iter_rows(min_row=2, values_only=True):
    if row[0]:
        preserved[row[0]] = {
            "execution_quality": row[17] or "",
            "mistake_tag":       row[24] or "",
        }
```

After computing auto tags, merge preserved values back before writing:
```python
trade.execution_quality = preserved.get(trade.trade_id, {}).get("execution_quality", "")
trade.mistake_tag       = preserved.get(trade.trade_id, {}).get("mistake_tag", "")
```

---

## Pipeline Wiring

### `scripts/journal_derive_trades.py`

After `derive_trades()`, before `export_trades()`:
```python
from domain.trading.journal.tag_engine import compute_tags
from pathlib import Path
MARKET_DATA_DIR = Path("artifacts/market_data")
trades = compute_tags(trades, MARKET_DATA_DIR)
```

---

## Tests

### `tests/domain/trading/journal/test_tag_engine.py`

**auction_state:**
- `test_auction_state_opening` — 06:45 → "opening"
- `test_auction_state_mid_day` — 08:00 → "mid_day"
- `test_auction_state_closing` — 12:45 → "closing"
- `test_auction_state_outside` — 14:00 → ""

**setup_tag:**
- `test_setup_tag_orb_long` — LONG breaks ORB high → "ORB"
- `test_setup_tag_orb_trap_short` — failed ORB high, SHORT → "ORB_trap"
- `test_setup_tag_orb_trap_long` — failed ORB low, LONG → "ORB_trap"
- `test_setup_tag_vwap_reclaim` — crosses VWAP after 07:00 → "VWAP_reclaim"
- `test_setup_tag_momentum` — 3 consecutive lower closes, SHORT → "momentum"
- `test_setup_tag_countertrend` — no match → "countertrend"
- `test_setup_tag_missing_bars` — no bar file → ""

**location_tag:**
- `test_location_range_high`, `test_location_range_low`
- `test_location_vwap`, `test_location_breakout`
- `test_location_extension`, `test_location_mid_range`

**market_state:**
- `test_market_trend`, `test_market_balance`
- `test_market_compression`, `test_market_expansion`, `test_market_unclear`

**acceptance_type:**
- `test_acceptance`, `test_rejection`, `test_failed_breakout`, `test_unclear`

**setup_quality:**
- `test_setup_quality_max` — all 6 criteria met → 6
- `test_setup_quality_zero` — all criteria fail → 0
- `test_setup_quality_mid_range_penalty` — mid_range → quality -= location point
- `test_setup_quality_vwap_extended_penalty` — extended_above/extended_below → quality -= VWAP alignment point

**decision_quality:**
- `test_decision_high`, `test_decision_medium`, `test_decision_low`

**trade_allowed:**
- `test_oversize_blocked` — qty > 150 → "N"
- `test_chasing_blocked` — same-direction within 60s of loser → "N"
- `test_clean_allowed` → "Y"

**MAE/MFE:**
- `test_mae_long`, `test_mae_short`
- `test_mfe_long`, `test_mfe_short`
- `test_mae_mfe_missing_bars` → (0.0, 0.0)

**Preservation:**
- `test_execution_quality_preserved` — round-trip export preserves manual value
- `test_mistake_tag_preserved` — round-trip export preserves manual value

---

## Acceptance Criteria

Before running `/pr`, check off every AC confirmable from code/tests.
Only leave `[ ]` for items requiring live journal inspection.

- [ ] `auction_state` correct for all time windows
- [ ] `setup_tag` correct for all 5 types including ORB_trap
- [ ] `setup_tag = ""` when bars missing (fail-open)
- [ ] `location_tag` correct for all 6 types
- [ ] `market_state` correct for all 5 types
- [ ] `acceptance_type` correct for all 4 types
- [ ] `setup_quality` 0–5 derived correctly from sub-criteria
- [ ] `vwap_condition` correct for all 5 types
- [ ] `entry_type` correct for initiative vs pullback
- [ ] `decision_quality` derived correctly from composite rules
- [ ] `mae` and `mfe` computed correctly from bar data for LONG and SHORT
- [ ] `mae = mfe = 0.0` when bars missing (fail-open)
- [ ] `trade_allowed` enforces oversize and chasing rules
- [ ] `execution_quality` never overwritten by pipeline
- [ ] `mistake_tag` never overwritten by pipeline
- [ ] Tags persist across re-runs (snapshot idempotency test passes)
- [ ] `trades_derived` columns 15–28 written correctly in Excel
- [ ] `pytest -q` passes (all existing + new tests)
- [ ] Career docs updated (5 files)
- [ ] A6 phase section marked COMPLETE in `context/project_status.md`
- [ ] Backlog section updated (A6 struck; A7 ← next up)

---

## System Outcome

**WHERE you make money:**
- by `location_tag` — range_high/range_low vs mid_range vs vwap
- by `setup_tag` — ORB vs ORB_trap vs VWAP_reclaim vs momentum
- by `market_state` — trend vs compression vs expansion

**WHAT kills you:**
- `location_tag = mid_range` trades
- `acceptance_type = unclear`
- low `setup_quality` (0–2)

**DRIFT detection:**
- Increase in `mistake_tag` frequency
- Increase in `decision_quality = low_quality`
- Increase in `trade_allowed = "N"`

**EDGE measurement:**
- `mfe / mae` ratio — are you cutting winners short or letting losers run?
- `setup_quality` vs `net_pnl` correlation — does pre-trade discipline predict outcome?

---

## Commit Plan

1. `feat(a6): add tag fields + MAE/MFE to Trade model`
2. `feat(a6): implement tag_engine.py with all auto-computed tags`
3. `feat(a6): extend export_trades to columns 15–28 with preservation`
4. `feat(a6): wire tag_engine into journal_derive_trades pipeline`
5. `test(a6): add unit tests for all tag types and preservation`
6. `docs: career docs and COMPLETE for A6`

---

## Autonomous Execution Sequence

1. Branch already created: `feature/phase-a6-tagging-rule-compliance`
2. Run in native Terminal.app:
   `python scripts/run_phase.py a6 tagging-rule-compliance --spec-file context/phases/a6_tagging_rule_compliance/NOTES.md`
3. Agent implements, tests, career docs, COMPLETE, /pr, push, `gh pr create`
4. **Human:** review PR on GitHub and click Merge
5. `/promote` → merge promotion PR → `/promote_done`
