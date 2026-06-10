# WF17 — Real-Time Setup Alerting

## Goal

Replace the manual process of: screenshot TOS chart → paste into ChatGPT → get
checklist + trade/no-trade → manually enter trade.

A polling daemon (`scripts/setup_detector.py`) runs during market hours (6:25–13:05
PST), fetches 1-min bars from the Schwab API every 60 seconds, detects trade setup
formation in real-time, looks up A7 edge data, and sends a Telegram push with a
setup checklist + TRADE / NO-TRADE recommendation — even when the user has no
charts open.

The user's only remaining action: glance at Telegram alert, open TOS mobile, enter
trade manually if they agree. ChatGPT is fully replaced.

**Also included:** Wire bar fetching into the daily pipeline so tag columns in
journal.xlsx are always fully populated. Currently `run_daily_pipeline.py` never
fetches bar data, so bar-dependent tags (location_tag, acceptance_type, setup_tag,
entry_type, vwap_at_entry) default to empty on any day bars aren't manually fetched.

---

## Scope

**New files:**
- `scripts/setup_detector.py` — real-time polling daemon
- `tests/scripts/test_setup_detector.py` — unit tests (no live API calls)
- `config/launchd/com.raheem.agentos.setup_detector.plist.template` — optional launch template

**Modified files:**
- `scripts/run_daily_pipeline.py` — add bar fetch + re-derive steps after daily_update

**Out of scope:** No changes to `domain/`, `adapters/`, `core_os/`, `schemas/`.
No changes to existing slash commands or scripts other than `run_daily_pipeline.py`.

---

## Part 1 — Wire Bar Fetch into Daily Pipeline

### Modify `scripts/run_daily_pipeline.py`

After the `run_daily_update.py` subprocess completes successfully, add two new steps
before `daily_analysis`:

**Step 1.5 — Fetch today's bars:**
```python
logger.info("[1.5/7] Fetching today's bar data...")
bar_result = subprocess.run(
    [sys.executable, "scripts/backfill_bars.py"],
    capture_output=True, text=True
)
if bar_result.returncode != 0:
    logger.warning(f"Bar fetch failed (non-fatal): {bar_result.stderr}")
else:
    logger.info("[1.5/7] Bar fetch complete.")
```

**Step 1.6 — Re-derive trades with fresh bar data:**
```python
logger.info("[1.6/7] Re-deriving trades with bar data...")
derive_result = subprocess.run(
    [sys.executable, "scripts/journal_derive_trades.py"],
    capture_output=True, text=True
)
if derive_result.returncode != 0:
    logger.warning(f"Re-derive failed (non-fatal): {derive_result.stderr}")
else:
    logger.info("[1.6/7] Re-derive complete.")
```

Both steps are **fail-open**: if Schwab API is down or bar fetch fails, log a warning
and continue. The pipeline must still deliver daily_analysis and Telegram regardless.

Update all subsequent step numbering in log messages from [2/7]→[2/9], [3/7]→[3/9],
etc. to reflect the two new steps.

---

## Part 2 — Setup Detector Daemon

### Entry Point

```bash
# Send live Telegram alerts during market hours
python scripts/setup_detector.py [--symbol TSLA]

# Print alerts to stdout instead of Telegram (for testing)
python scripts/setup_detector.py [--symbol TSLA] --dry-run

# Stop: Ctrl-C, or touch config/STOP_TRADING
```

Runs until market close (13:05 PST) then exits cleanly. Kill switch check at startup
and each poll cycle.

---

### Constants

```python
REPO = Path(__file__).resolve().parent.parent
EDGE_TABLE_PATH = REPO / "artifacts/edge_table/edge_table.json"

# Market hours — naive PST minutes since midnight
MARKET_OPEN_MIN   = 6 * 60 + 25    # 385 — 6:25 PST
MARKET_CLOSE_MIN  = 13 * 60 + 5    # 785 — 13:05 PST

# Detection thresholds — mirror tag_engine values
VWAP_TOL_PCT        = 0.0015   # 0.15% — matches tag_engine _location_tag vwap threshold
BREAKOUT_THRESH_PCT = 0.001    # 0.1% above prior session high to avoid false triggers
EXTENDED_BARS       = 3        # consecutive bars on one side of VWAP before reclaim fires
COOLDOWN_BARS       = 10       # bars before same setup can re-alert
RESET_DISTANCE_PCT  = 0.005    # 0.5% — price must move this far away to reset cooldown

POLL_INTERVAL_SEC   = 60
```

---

### Timezone Convention

**Naive PST throughout — identical to tag_engine convention.**

```python
now_pst = datetime.utcnow() - timedelta(hours=8)
```

Do NOT use `pytz` or `zoneinfo`. Do NOT introduce timezone-aware datetimes. The bar
loader must convert epoch-ms exactly as tag_engine does:
```python
ts = datetime.utcfromtimestamp(c["datetime"] / 1000) - timedelta(hours=8)
```

---

### Dataclasses

```python
@dataclass
class DetectedSetup:
    pattern_type: str     # "vwap_acceptance"|"vwap_rejection"|"range_breakout"|"vwap_reclaim"
    direction: str        # "LONG"|"SHORT"
    reference_level: float   # VWAP value, or session high/low that triggered
    current_price: float     # close of the triggering bar
    trigger_bar_ts: datetime # naive PST — when setup was confirmed
    location_tag: str     # for edge lookup: "vwap"|"range_high"|"range_low"
    acceptance_type: str  # for edge lookup: "acceptance"|"rejection"|"unclear"
    setup_tag: str        # for edge lookup: e.g. "vwap_reclaim"|"momentum"
    market_state: str     # for edge lookup: computed from last 10 bars
    auction_state: str    # for edge lookup: "opening"|"mid_day"|"closing"

@dataclass
class AlertRecord:
    dedup_key: tuple
    bar_index_at_alert: int
    reference_level: float
```

---

### Function Specifications

Implement functions in this exact order within the file:

---

#### `compute_session_vwap(bars: list[dict]) -> float | None`

Cumulative VWAP from first bar through last bar in list.
Identical algorithm to `tag_engine._compute_vwap` — port directly.

```python
total_pv = 0.0
total_vol = 0.0
for b in bars:
    typical = (b["high"] + b["low"] + b["close"]) / 3.0
    total_pv += typical * float(b["volume"])
    total_vol += float(b["volume"])
if total_vol == 0:
    return None
return total_pv / total_vol
```

---

#### `_compute_market_state_live(bars: list[dict]) -> str`

Port `tag_engine._market_state` logic to operate on a bar list directly.
Use `bars[-10:]` as the window. Return same categories: `balance`, `compression`,
`expansion`, `trend`, `unclear`.

Copy the exact thresholds from `tag_engine._market_state`:
- balance: total range < 0.3% of midpoint
- compression: 3+ consecutive bars with strictly shrinking ranges
- expansion: 3+ consecutive bars with strictly growing ranges
- trend: 7+ of 10 bars directional (high > prev_high AND low > prev_low, or both lower)
- unclear: default

---

#### `_compute_auction_state_live(ts: datetime) -> str`

Port `tag_engine._auction_state`. Use same minute boundaries as the existing
implementation. Returns `"opening"`, `"mid_day"`, or `"closing"`.

---

#### `detect_vwap_setups(bars: list[dict], vwap: float) -> list[DetectedSetup]`

Detects VWAP acceptance and VWAP rejection patterns.

**Algorithm:**

For each direction (LONG, SHORT) independently:

1. Find the most recent VWAP cross in the last 8 bars:
   - LONG cross: `bars[i-1]["close"] < vwap` AND `bars[i]["close"] >= vwap * (1 + VWAP_TOL_PCT)`
   - SHORT cross: `bars[i-1]["close"] > vwap` AND `bars[i]["close"] <= vwap * (1 - VWAP_TOL_PCT)`

2. After the cross (bars i+1 through i+3), find "test bars":
   - A bar tests VWAP if: `b["low"] <= vwap * (1 + VWAP_TOL_PCT)` AND `b["high"] >= vwap * (1 - VWAP_TOL_PCT)`

3. Classify:
   - **acceptance**: 2+ bars test VWAP, or 1 test bar closes on the original side of VWAP
     (for LONG: `test_bar["close"] >= vwap`; for SHORT: `test_bar["close"] <= vwap`)
   - **rejection**: exactly 1 test bar, next bar does NOT test VWAP and closes on
     the opposite side from the cross direction
   - If neither → no setup for this direction

4. Alert fires on the confirmation bar (the bar after the last test bar).

Return list of `DetectedSetup` objects. `location_tag = "vwap"` for both patterns.
`acceptance_type` = `"acceptance"` or `"rejection"` as classified.
`setup_tag = "vwap_reclaim"` if the cross came after 3+ bars on one side; else `"pullback"`.

---

#### `detect_range_breakout(bars: list[dict]) -> list[DetectedSetup]`

Detects breakout above session high or below session low.

```python
if len(bars) < 2:
    return []

prior_bars = bars[:-1]
current_bar = bars[-1]

session_high_prior = max(b["high"] for b in prior_bars)
session_low_prior  = min(b["low"]  for b in prior_bars)

setups = []

# LONG breakout
if current_bar["close"] > session_high_prior * (1 + BREAKOUT_THRESH_PCT):
    setups.append(DetectedSetup(
        pattern_type="range_breakout",
        direction="LONG",
        reference_level=session_high_prior,
        current_price=current_bar["close"],
        trigger_bar_ts=current_bar["ts"],
        location_tag="range_high",
        acceptance_type="unclear",
        setup_tag="momentum",
        market_state="",   # filled in by detect_setups caller
        auction_state="",
    ))

# SHORT breakout
if current_bar["close"] < session_low_prior * (1 - BREAKOUT_THRESH_PCT):
    setups.append(DetectedSetup(
        pattern_type="range_breakout",
        direction="SHORT",
        reference_level=session_low_prior,
        current_price=current_bar["close"],
        trigger_bar_ts=current_bar["ts"],
        location_tag="range_low",
        acceptance_type="unclear",
        setup_tag="momentum",
        market_state="",
        auction_state="",
    ))

return setups
```

The `prior_bars = bars[:-1]` is critical — the current bar is NOT included in the
session high/low it breaks above. Otherwise every bar that sets a marginal new high
triggers a false breakout alert.

---

#### `detect_vwap_reclaim(bars: list[dict], vwap: float) -> list[DetectedSetup]`

Detects VWAP reclaim after extended period on one side.

```python
if len(bars) < EXTENDED_BARS + 1:
    return []

extended = bars[-(EXTENDED_BARS + 1):-1]   # last EXTENDED_BARS bars before current
current  = bars[-1]

# LONG reclaim: extended bars all below VWAP, current closes above
if (all(b["close"] < vwap for b in extended)
        and current["close"] >= vwap * (1 + VWAP_TOL_PCT)):
    return [DetectedSetup(
        pattern_type="vwap_reclaim",
        direction="LONG",
        reference_level=vwap,
        current_price=current["close"],
        trigger_bar_ts=current["ts"],
        location_tag="vwap",
        acceptance_type="unclear",
        setup_tag="vwap_reclaim",
        market_state="",
        auction_state="",
    )]

# SHORT reclaim: extended bars all above VWAP, current closes below
if (all(b["close"] > vwap for b in extended)
        and current["close"] <= vwap * (1 - VWAP_TOL_PCT)):
    return [DetectedSetup(
        pattern_type="vwap_reclaim",
        direction="SHORT",
        reference_level=vwap,
        current_price=current["close"],
        trigger_bar_ts=current["ts"],
        location_tag="vwap",
        acceptance_type="unclear",
        setup_tag="vwap_reclaim",
        market_state="",
        auction_state="",
    )]

return []
```

---

#### `detect_setups(bars, vwap, market_state, auction_state) -> list[DetectedSetup]`

Master detection function. Calls all three detectors and attaches context tags.

```python
if len(bars) < 4 or vwap is None:
    return []

setups: list[DetectedSetup] = []
setups.extend(detect_vwap_setups(bars, vwap))
setups.extend(detect_range_breakout(bars))
setups.extend(detect_vwap_reclaim(bars, vwap))

for s in setups:
    s.market_state = market_state
    s.auction_state = auction_state

return setups
```

---

#### `_make_dedup_key(setup: DetectedSetup) -> tuple`

```python
level_bucket = round(setup.reference_level * 4) / 4   # nearest $0.25
return (setup.pattern_type, setup.direction, level_bucket)
```

---

#### `is_duplicate(setup, recent_alerts, bar_index, current_price) -> bool`

```python
key = _make_dedup_key(setup)
if key not in recent_alerts:
    return False
record = recent_alerts[key]
# Reset cooldown if price moved far from the level
dist = abs(current_price - record.reference_level) / record.reference_level
if dist > RESET_DISTANCE_PCT:
    del recent_alerts[key]
    return False
return (bar_index - record.bar_index_at_alert) < COOLDOWN_BARS
```

---

#### `_build_query_tags(setup: DetectedSetup) -> dict`

Builds the tag dict passed to `lookup_edge()`.

```python
tags = {}
if setup.location_tag:
    tags["location_tag"] = setup.location_tag
if setup.acceptance_type and setup.acceptance_type != "unclear":
    tags["acceptance_type"] = setup.acceptance_type
if setup.setup_tag:
    tags["setup_tag"] = setup.setup_tag
if setup.market_state and setup.market_state != "unclear":
    tags["market_state"] = setup.market_state
if setup.auction_state:
    tags["auction_state"] = setup.auction_state
return tags
```

---

#### `make_recommendation(setup: DetectedSetup, edge: dict | None) -> str`

```python
if edge is None:
    return "UNCERTAIN"
signal = edge.get("edge_signal", "")
if signal == "POSITIVE_EDGE":
    return "TRADE"
if signal == "NEGATIVE_EDGE":
    return "NO-TRADE"
return "UNCERTAIN"
```

---

#### `format_alert(symbol, setup, edge, recommendation) -> str`

Lines must be ≤ 60 characters (Telegram-ready).

**Checklist logic:**
- Location: always ✓ (the location_tag IS the context — it's always a valid setup anchor)
- Structure: ✓ if `setup.market_state in ("trend", "compression", "expansion")`; else ✗
- Accept: ✓ if `setup.acceptance_type in ("acceptance", "rejection", "failed_breakout")`; else ✗
- Volatility: ✓ if `setup.market_state not in ("balance", "unclear", "")`; else ✗

**Price display:** show percentage from reference level:
```python
pct = (setup.current_price - setup.reference_level) / setup.reference_level * 100
pct_str = f"{pct:+.2f}%"
```

**TRADE format:**
```
⚡ {SYMBOL} Setup — {HH:MM} PST

Pattern:  {pattern_label} ({LONG/SHORT})
{Level label}: ${level:.2f}
Current:  ${price:.2f} ({pct})

Location:  {location_tag:<14} ✓
Structure: {market_state:<14} {✓/✗}
Accept:    {acceptance_type:<14} {✓/✗}
Volatility:{market_state:<14} {✓/✗}

A7 Edge: E={expectancy:+.2f}  WR={win_rate:.1f}%  n={n}
Signal: {edge_signal}

→ TRADE
Watch: hold {above/below} ${level:.2f}
```

**NO-TRADE format** — same header + checklist + A7 edge, then:
```
→ NO-TRADE
Reason: {primary failing criterion}
```

**UNCERTAIN format** — same header + checklist, then:
```
A7 Edge: n={n} ({edge_signal or "no data"})

→ UNCERTAIN — use judgment
```

**Pattern labels:**
- `vwap_acceptance` → `"VWAP Acceptance"`
- `vwap_rejection` → `"VWAP Rejection"`
- `range_breakout` → `"Range Breakout"`
- `vwap_reclaim` → `"VWAP Reclaim"`

**Level labels:**
- vwap patterns → `"VWAP"`
- range_high → `"Prior high"`
- range_low → `"Prior low"`

**Watch line direction:**
- LONG → `"hold above"`
- SHORT → `"hold below"`

**Reason line** (NO-TRADE only): pick the first failing criterion:
- Structure ✗ → `"balance structure, no clear direction"`
- Accept ✗ → `"no acceptance/rejection confirmation"`
- Volatility ✗ → `"balance volatility, no expansion"`

If edge is None or insufficient: omit A7 Edge line entirely in NO-TRADE/UNCERTAIN.

---

#### `fetch_latest_bars(api, symbol: str, target_date: date, n: int = 60) -> list[dict]`

Fetches today's 1-min bars from the Schwab API.

Use `SchwabApiClient.get_price_history()` with `start_date=target_date`,
`end_date=target_date`, `frequency_type="minute"`, `frequency=1`.

Convert candles using the same naive PST conversion as `tag_engine._load_bars`:
```python
ts = datetime.utcfromtimestamp(c["datetime"] / 1000) - timedelta(hours=8)
```

Filter to bars where `ts.hour * 60 + ts.minute >= MARKET_OPEN_MIN` (>= 6:25 PST).

Return the last `n` bars. On any exception (API error, auth error): log to stderr,
return `[]`. The poll loop must not crash on a transient API error.

---

#### `_load_edge_table() -> dict`

```python
if not EDGE_TABLE_PATH.exists():
    print(f"[setup_detector] WARNING: edge table not found", file=sys.stderr)
    return {}
try:
    return json.loads(EDGE_TABLE_PATH.read_text())
except Exception as e:
    print(f"[setup_detector] WARNING: could not load edge table: {e}", file=sys.stderr)
    return {}
```

Returns `{}` on any failure — detector continues with UNCERTAIN recommendations.

---

#### `_send_telegram(text: str, bot_token: str, chat_id: str) -> None`

```python
if len(text) > 4000:
    text = text[:4000] + "\n\n[truncated]"
try:
    resp = requests.post(
        f"https://api.telegram.org/bot{bot_token}/sendMessage",
        json={"chat_id": chat_id, "text": text},
        timeout=10,
    )
    if not resp.ok:
        print(f"[setup_detector] Telegram error {resp.status_code}", file=sys.stderr)
except Exception as e:
    print(f"[setup_detector] Telegram send failed: {e}", file=sys.stderr)
```

Fail-open — never raises. A Telegram outage must not stop the detection loop.

---

#### `_is_market_hours() -> bool`

```python
now_pst = datetime.utcnow() - timedelta(hours=8)
if now_pst.weekday() >= 5:   # Saturday=5, Sunday=6
    return False
total_min = now_pst.hour * 60 + now_pst.minute
return MARKET_OPEN_MIN <= total_min <= MARKET_CLOSE_MIN
```

---

#### `main()`

```python
def main() -> None:
    parser = argparse.ArgumentParser(description="Real-time setup alerting daemon")
    parser.add_argument("--symbol", default="TSLA")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print alerts to stdout instead of sending Telegram")
    args = parser.parse_args()

    load_dotenv(REPO / ".env")

    if is_kill_switch_active():
        print("KILL SWITCH ACTIVE — aborting.", file=sys.stderr)
        sys.exit(1)

    edge_table = _load_edge_table()

    oauth = SchwabOAuthClient.from_env()   # same pattern as other Schwab scripts
    api   = SchwabApiClient(oauth)

    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat_id   = os.getenv("TELEGRAM_CHAT_ID", "")

    recent_alerts: dict[tuple, AlertRecord] = {}
    bar_index = 0

    print(f"[setup_detector] {args.symbol} | dry_run={args.dry_run}")
    print(f"[setup_detector] Market hours 06:25–13:05 PST | polling every 60s")

    while _is_market_hours():
        if is_kill_switch_active():
            print("[setup_detector] Kill switch activated — stopping.", flush=True)
            break

        bars = fetch_latest_bars(api, args.symbol, date.today(), n=60)

        if bars:
            vwap       = compute_session_vwap(bars)
            market_st  = _compute_market_state_live(bars)
            auction_st = _compute_auction_state_live(bars[-1]["ts"])
            current_px = bars[-1]["close"]

            setups = detect_setups(bars, vwap, market_st, auction_st)

            for setup in setups:
                if not is_duplicate(setup, recent_alerts, bar_index, current_px):
                    edge           = lookup_edge(edge_table, _build_query_tags(setup))
                    recommendation = make_recommendation(setup, edge)
                    message        = format_alert(args.symbol, setup, edge, recommendation)

                    if args.dry_run:
                        print(message)
                        print("---")
                    elif bot_token and chat_id:
                        _send_telegram(message, bot_token, chat_id)
                    else:
                        print("[setup_detector] No Telegram creds — dry output:")
                        print(message)

                    key = _make_dedup_key(setup)
                    recent_alerts[key] = AlertRecord(
                        dedup_key=key,
                        bar_index_at_alert=bar_index,
                        reference_level=setup.reference_level,
                    )

        bar_index += 1
        time.sleep(POLL_INTERVAL_SEC)

    print("[setup_detector] Market hours ended — exiting.", flush=True)


if __name__ == "__main__":
    main()
```

---

### Imports Required

```python
import argparse
import json
import os
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import requests
from dotenv import load_dotenv

from adapters.broker.schwab.api_client import SchwabApiClient
from adapters.broker.schwab.oauth_client import SchwabOAuthClient
from core_os.safety.kill_switch import is_kill_switch_active
from scripts.compute_edge_table import lookup_edge
```

Verify the exact import paths for `SchwabApiClient` and `SchwabOAuthClient` by reading
the existing `scripts/backfill_bars.py` — use the same import style.

---

## Part 3 — Tests: `tests/scripts/test_setup_detector.py`

No live API calls. All bar data is synthetic. Use `unittest.mock` for `datetime.utcnow`.

### Fixture builder

```python
def _make_bars(closes: list[float], base_vwap: float = 365.0) -> list[dict]:
    """Build synthetic bars. High = close + 0.10, Low = close - 0.10, Vol = 1000."""
    base_ts = datetime(2026, 4, 15, 6, 30)   # naive PST
    bars = []
    for i, close in enumerate(closes):
        bars.append({
            "open":   close,
            "high":   close + 0.10,
            "low":    close - 0.10,
            "close":  close,
            "volume": 1000,
            "ts":     base_ts + timedelta(minutes=i),
        })
    return bars
```

### Test classes

**`TestComputeSessionVwap`**
- `test_basic_vwap_calculation`: 3 bars with known H/L/C/V → assert VWAP matches manual calculation
- `test_zero_volume_returns_none`: all bars have volume=0 → returns None
- `test_single_bar`: one bar → VWAP == typical price of that bar

**`TestDetectVwapSetups`**
- `test_long_cross_then_acceptance`: bars 0-2 close at 364.0 (below vwap=365), bar 3 close=365.6 (cross), bar 4 low=364.9/high=365.1/close=365.3 (tests vwap), bar 5 close=365.5 (confirms above) → 1 LONG vwap_acceptance setup returned
- `test_no_alert_without_retest`: cross at bar 3, bars 4-6 all close well above vwap (no test bar) → no setup
- `test_rejection_pattern`: cross at bar 3, bar 4 tests vwap, bar 5 close=366.5 (moves away, no test) → vwap_rejection
- `test_insufficient_bars`: fewer than 4 bars → []
- `test_short_cross_then_acceptance`: symmetric short case → SHORT vwap_acceptance

**`TestDetectRangeBreakout`**
- `test_long_breakout_above_threshold`: prior high=$368.10, current close=$368.48 → LONG range_breakout setup
- `test_no_breakout_marginal_new_high`: current close=$368.11 (only +0.003% above) → no setup
- `test_short_breakout_below_session_low`: prior low=$362.00, current close=$361.62 (-0.11%) → SHORT range_breakout
- `test_insufficient_bars`: only 1 bar → []

**`TestDetectVwapReclaim`**
- `test_long_reclaim`: 3 bars close at 364.0 (below vwap=365), current close=365.6 → LONG vwap_reclaim
- `test_not_enough_extended_bars`: only 2 bars below vwap → no setup (needs EXTENDED_BARS=3)
- `test_short_reclaim`: 3 bars above, current below → SHORT vwap_reclaim

**`TestDeduplication`**
- `test_same_setup_not_re_alerted`: alert at bar_index=0, check same setup at bar_index=5 → duplicate (< COOLDOWN_BARS=10)
- `test_cooldown_expires_after_10_bars`: alert at bar 0, check at bar 11 → not duplicate
- `test_reset_on_price_distance`: alert at reference $365.00, current_price=$368.00 (>0.5% away) → cooldown resets, not duplicate
- `test_different_direction_not_duplicate`: LONG and SHORT at same level → different dedup keys

**`TestMakeRecommendation`**
- `test_positive_edge_maps_to_trade`: edge = {"edge_signal": "POSITIVE_EDGE"} → "TRADE"
- `test_negative_edge_maps_to_no_trade`: → "NO-TRADE"
- `test_uncertain_maps_to_uncertain`: → "UNCERTAIN"
- `test_insufficient_data_maps_to_uncertain`: → "UNCERTAIN"
- `test_none_edge_maps_to_uncertain`: edge=None → "UNCERTAIN"

**`TestFormatAlert`**
- `test_trade_alert_contains_watch_line`: recommendation="TRADE" → "Watch:" in output
- `test_no_trade_alert_contains_reason`: recommendation="NO-TRADE" → "Reason:" in output
- `test_uncertain_alert_contains_judgment_phrase`: recommendation="UNCERTAIN" → "use judgment" in output
- `test_structure_checkmark_for_trend`: market_state="trend" → "✓" next to Structure
- `test_structure_x_for_balance`: market_state="balance" → "✗" next to Structure
- `test_lines_under_60_chars`: all lines in formatted output ≤ 60 chars

**`TestMarketHours`**
- `test_weekday_during_hours_returns_true`: mock utcnow to 14:30 UTC (=6:30 PST) on weekday → True
- `test_weekend_returns_false`: mock to Saturday → False
- `test_before_open_returns_false`: 14:00 UTC (=6:00 PST) → False
- `test_after_close_returns_false`: 21:10 UTC (=13:10 PST) → False

---

## Part 4 — launchd Template (optional)

### `config/launchd/com.raheem.agentos.setup_detector.plist.template`

Fires at 6:25 PST on weekdays. The script runs its internal poll loop until 13:05
then exits — launchd fires it once per trading day.

Follow the exact format of any existing plist template in `config/launchd/`.
Set `StartCalendarInterval` to `{Hour: 14, Minute: 25}` (6:25 PST = 14:25 UTC).
Include `Weekday` keys for Mon–Fri (1–5), one entry per day.

Mark in the template comments: "Not activated by default. To install:
`cp config/launchd/com.raheem.agentos.setup_detector.plist.template
~/Library/LaunchAgents/com.raheem.agentos.setup_detector.plist && launchctl load ...`"

---

## Definition of Done

- [ ] `pytest tests/scripts/test_setup_detector.py` — all test classes pass
- [ ] `pytest -q` — full suite still passes (357+ tests)
- [ ] `python scripts/setup_detector.py --symbol TSLA --dry-run` — runs without error,
      exits cleanly at 13:05 PST or on Ctrl-C
- [ ] Kill switch stops the daemon (exit code 1)
- [ ] `run_daily_pipeline.py` has bar fetch + re-derive steps (1.5 and 1.6) wired in
- [ ] Live run (or dry-run during market hours) produces correctly formatted alerts
      matching Telegram format spec
- [ ] Career docs updated (all 5 files)
- [ ] Phase WF17 marked COMPLETE in `context/project_status.md`

---

## Real-World Validation (Apr 15 Examples)

After implementation, validate against these two known setups from Apr 15 2026:

**Setup 1 — VWAP Acceptance (6:36–6:38):**
- TSLA closed above VWAP ($365.48) at 6:36
- Retested VWAP at 6:38, held above
- Expected: `detect_vwap_setups` returns LONG vwap_acceptance setup
- Expected alert time: 6:39 PST (after 6:38 bar closes)

**Setup 2 — Range Breakout (~7:50):**
- TSLA broke above session high after 7:47
- Expected: `detect_range_breakout` returns LONG range_breakout setup
- Expected alert time: ~7:51 PST (after breakout bar closes)

Run `python scripts/setup_detector.py --symbol TSLA --dry-run` during market hours
on a future trading day to verify both pattern types fire correctly.
