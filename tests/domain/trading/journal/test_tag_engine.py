"""
Unit tests for domain/trading/journal/tag_engine.py

Covers:
  - auction_state (all windows + outside)
  - setup_tag (ORB, ORB_trap, VWAP_reclaim, momentum, countertrend, missing bars)
  - location_tag (all 6 types)
  - market_state (all 5 types)
  - acceptance_type (acceptance, rejection, failed_breakout, unclear)
  - setup_quality (max, zero, mid_range penalty, vwap extended penalty)
  - decision_quality (high, medium, low)
  - trade_allowed (oversize, chasing, clean)
  - MAE/MFE (LONG, SHORT, missing bars)
  - manual field preservation (execution_quality, mistake_tag)
"""

import json
import tempfile
from datetime import datetime, date
from decimal import Decimal
from pathlib import Path
from typing import List, Optional

import pytest
from openpyxl import Workbook

from adapters.broker.tos.trade_export import (
    EXPECTED_HEADERS,
    TRADES_SHEET_NAME,
    COL_EXEC_QUALITY,
    COL_MISTAKE_TAG,
    export_trades,
)
from domain.trading.journal.models import Trade
from domain.trading.journal.tag_engine import (
    _auction_state,
    _setup_tag,
    _location_tag,
    _market_state,
    _acceptance_type,
    _setup_quality,
    _vwap_condition,
    _entry_type,
    _decision_quality,
    _trade_allowed,
    _mae_mfe,
    _load_bars,
    _compute_vwap,
    compute_tags,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_trade(
    trade_id: str = "T1",
    symbol: str = "TSLA",
    direction: str = "LONG",
    open_ts: datetime = datetime(2026, 4, 2, 6, 45, 0),
    close_ts: datetime = datetime(2026, 4, 2, 7, 15, 0),
    qty: int = 100,
    entry_price: float = 200.0,
    exit_price: float = 202.0,
    net_pnl: float = 200.0,
    max_abs_pos: int = 100,
    execution_quality: str = "",
    mistake_tag: str = "",
) -> Trade:
    return Trade(
        trade_id=trade_id,
        symbol=symbol,
        direction=direction,
        open_timestamp=open_ts,
        close_timestamp=close_ts,
        total_quantity=Decimal(str(qty)),
        avg_entry_price=Decimal(str(entry_price)),
        avg_exit_price=Decimal(str(exit_price)),
        gross_pnl=Decimal(str(net_pnl)),
        total_commission=Decimal("0"),
        total_fees=Decimal("0"),
        net_pnl=Decimal(str(net_pnl)),
        holding_minutes=30,
        max_abs_position=Decimal(str(max_abs_pos)),
        execution_quality=execution_quality,
        mistake_tag=mistake_tag,
    )


def _make_candle(
    ts: datetime,
    open_: float,
    high: float,
    low: float,
    close: float,
    volume: int = 10000,
) -> dict:
    return {
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
        "ts": ts,
    }


def _write_bar_file(
    market_data_dir: Path,
    trade_date: date,
    symbol: str,
    candles_raw: list,  # list of (ts_pst, open, high, low, close, volume)
) -> None:
    """Write a _1min.json file with proper epoch-ms format."""
    date_dir = market_data_dir / trade_date.isoformat()
    date_dir.mkdir(parents=True, exist_ok=True)
    candles_json = []
    for ts_pst, o, h, l, c, vol in candles_raw:
        # Convert naive PST to epoch ms (UTC = PST + 8h)
        from datetime import timedelta
        ts_utc = ts_pst + timedelta(hours=8)
        epoch_ms = int(ts_utc.timestamp() * 1000)
        candles_json.append({
            "open": o, "high": h, "low": l, "close": c,
            "volume": vol, "datetime": epoch_ms,
        })
    data = {"symbol": symbol, "empty": False, "candles": candles_json}
    path = date_dir / f"{symbol}_1min.json"
    with open(path, "w") as fh:
        json.dump(data, fh)


# ---------------------------------------------------------------------------
# auction_state
# ---------------------------------------------------------------------------


def test_auction_state_opening():
    ts = datetime(2026, 4, 2, 6, 45, 0)
    assert _auction_state(ts) == "opening"


def test_auction_state_mid_day():
    ts = datetime(2026, 4, 2, 8, 0, 0)
    assert _auction_state(ts) == "mid_day"


def test_auction_state_closing():
    ts = datetime(2026, 4, 2, 12, 45, 0)
    assert _auction_state(ts) == "closing"


def test_auction_state_outside():
    ts = datetime(2026, 4, 2, 14, 0, 0)
    assert _auction_state(ts) == ""


def test_auction_state_boundary_7am_is_mid_day():
    """07:00 exactly is mid_day (opening ends at <07:00)."""
    ts = datetime(2026, 4, 2, 7, 0, 0)
    assert _auction_state(ts) == "mid_day"


def test_auction_state_boundary_630_is_opening():
    ts = datetime(2026, 4, 2, 6, 30, 0)
    assert _auction_state(ts) == "opening"


# ---------------------------------------------------------------------------
# setup_tag
# ---------------------------------------------------------------------------


def test_setup_tag_orb_long():
    """LONG entry breaking above ORB high → 'ORB'."""
    orb_high = 200.0
    trade = _make_trade(
        direction="LONG",
        open_ts=datetime(2026, 4, 2, 6, 50, 0),
        entry_price=201.0,
    )
    candles = [
        # ORB candle: 06:30–06:35 high = 200.0
        _make_candle(datetime(2026, 4, 2, 6, 30, 0), 198.0, 200.0, 197.0, 199.0),
        _make_candle(datetime(2026, 4, 2, 6, 31, 0), 199.0, 200.0, 198.0, 199.5),
    ]
    result = _setup_tag(trade, candles)
    assert result == "ORB"


def test_setup_tag_orb_trap_short():
    """Failed ORB high break → SHORT entry → 'ORB_trap'."""
    trade = _make_trade(
        direction="SHORT",
        open_ts=datetime(2026, 4, 2, 7, 15, 0),
        entry_price=199.0,
    )
    candles = [
        # ORB candle: high = 200.0
        _make_candle(datetime(2026, 4, 2, 6, 30, 0), 198.0, 200.0, 197.0, 199.0),
        # Post-ORB: breaks above 200 then closes below 200 (failed breakout)
        _make_candle(datetime(2026, 4, 2, 6, 36, 0), 199.5, 201.0, 199.0, 201.0),  # breach
        _make_candle(datetime(2026, 4, 2, 6, 37, 0), 201.0, 201.5, 198.0, 199.5),  # reversal close < 200
    ]
    result = _setup_tag(trade, candles)
    assert result == "ORB_trap"


def test_setup_tag_orb_trap_long():
    """Failed ORB low break → LONG entry → 'ORB_trap'."""
    trade = _make_trade(
        direction="LONG",
        open_ts=datetime(2026, 4, 2, 7, 15, 0),
        entry_price=198.0,
    )
    candles = [
        # ORB: low = 197.0
        _make_candle(datetime(2026, 4, 2, 6, 30, 0), 198.0, 200.0, 197.0, 198.0),
        # Post-ORB: breaks below 197 then closes above 197 (failed breakdown)
        _make_candle(datetime(2026, 4, 2, 6, 36, 0), 197.5, 198.0, 196.0, 196.5),  # breach
        _make_candle(datetime(2026, 4, 2, 6, 37, 0), 196.5, 198.5, 196.0, 197.5),  # reversal close > 197
    ]
    result = _setup_tag(trade, candles)
    assert result == "ORB_trap"


def test_setup_tag_vwap_reclaim():
    """Entry after 07:00 crossing VWAP from below → 'VWAP_reclaim'."""
    # VWAP will be ~200 based on candles; entry crosses from below
    trade = _make_trade(
        direction="LONG",
        open_ts=datetime(2026, 4, 2, 8, 0, 0),
        entry_price=200.5,
    )
    # Candles: volume-weighted to make VWAP ≈ 200
    candles = [
        _make_candle(datetime(2026, 4, 2, 6, 30, 0), 200.0, 200.2, 199.8, 200.0, volume=50000),
        _make_candle(datetime(2026, 4, 2, 7, 0, 0),  199.0, 199.5, 198.5, 199.0, volume=10000),
        _make_candle(datetime(2026, 4, 2, 7, 59, 0), 199.5, 200.0, 199.0, 199.8, volume=5000),  # prev close < vwap
    ]
    result = _setup_tag(trade, candles)
    assert result == "VWAP_reclaim"


def test_setup_tag_momentum():
    """3 consecutive lower closes before SHORT → 'momentum'."""
    trade = _make_trade(
        direction="SHORT",
        open_ts=datetime(2026, 4, 2, 9, 0, 0),
        entry_price=195.0,
    )
    candles = [
        _make_candle(datetime(2026, 4, 2, 8, 57, 0), 200.0, 201.0, 199.0, 200.0),
        _make_candle(datetime(2026, 4, 2, 8, 58, 0), 199.5, 200.0, 198.0, 198.0),
        _make_candle(datetime(2026, 4, 2, 8, 59, 0), 198.0, 198.5, 196.0, 196.0),
    ]
    result = _setup_tag(trade, candles)
    assert result == "momentum"


def test_setup_tag_countertrend():
    """No match → 'countertrend'."""
    trade = _make_trade(
        direction="LONG",
        open_ts=datetime(2026, 4, 2, 9, 30, 0),
        entry_price=200.0,
    )
    # Mixed candles: no clear pattern
    candles = [
        _make_candle(datetime(2026, 4, 2, 9, 27, 0), 200.0, 201.0, 199.0, 200.5),
        _make_candle(datetime(2026, 4, 2, 9, 28, 0), 200.5, 202.0, 199.5, 199.0),
        _make_candle(datetime(2026, 4, 2, 9, 29, 0), 199.0, 200.0, 198.5, 200.0),
    ]
    result = _setup_tag(trade, candles)
    assert result == "countertrend"


def test_setup_tag_missing_bars():
    """No bar file → setup_tag = ''."""
    trade = _make_trade()
    result = _setup_tag(trade, None)
    assert result == ""


# ---------------------------------------------------------------------------
# location_tag
# ---------------------------------------------------------------------------


def _make_candles_for_location(entry_ts: datetime, entry_price: float) -> list:
    """Make minimal candles for location tests."""
    return [
        _make_candle(
            datetime(entry_ts.year, entry_ts.month, entry_ts.day, 6, 30, 0),
            entry_price - 2, entry_price - 0.5, entry_price - 3, entry_price - 1,
            volume=50000,
        ),
        _make_candle(
            datetime(entry_ts.year, entry_ts.month, entry_ts.day, 6, 45, 0),
            entry_price - 1, entry_price - 0.1, entry_price - 1.5, entry_price - 0.5,
            volume=30000,
        ),
    ]


def test_location_range_high():
    """Entry within 0.1% of session high → 'range_high'."""
    session_high = 200.0
    entry_price = 200.0  # exactly at high
    trade = _make_trade(
        open_ts=datetime(2026, 4, 2, 8, 0, 0),
        entry_price=entry_price,
    )
    candles = [
        _make_candle(datetime(2026, 4, 2, 6, 30, 0), 198.0, session_high, 197.0, 199.0, volume=50000),
        _make_candle(datetime(2026, 4, 2, 7, 0, 0),  199.0, 199.5, 198.0, 199.0, volume=20000),
    ]
    result = _location_tag(trade, candles)
    assert result == "range_high"


def test_location_range_low():
    """Entry within 0.1% of session low → 'range_low'."""
    session_low = 197.0
    entry_price = 197.0
    trade = _make_trade(
        open_ts=datetime(2026, 4, 2, 8, 0, 0),
        entry_price=entry_price,
    )
    candles = [
        _make_candle(datetime(2026, 4, 2, 6, 30, 0), 200.0, 201.0, session_low, 199.0, volume=50000),
        _make_candle(datetime(2026, 4, 2, 7, 0, 0),  199.0, 200.0, 198.0, 199.0, volume=20000),
    ]
    result = _location_tag(trade, candles)
    assert result == "range_low"


def test_location_vwap():
    """Entry within 0.15% of VWAP → 'vwap'."""
    entry_price = 200.0
    trade = _make_trade(
        open_ts=datetime(2026, 4, 2, 8, 0, 0),
        entry_price=entry_price,
    )
    # Candles designed so VWAP ≈ entry_price
    candles = [
        _make_candle(datetime(2026, 4, 2, 6, 30, 0), 199.5, 200.5, 199.0, 200.0, volume=100000),
        _make_candle(datetime(2026, 4, 2, 7, 0, 0),  200.0, 200.2, 199.8, 200.0, volume=50000),
    ]
    result = _location_tag(trade, candles)
    assert result == "vwap"


def test_location_breakout():
    """Entry within 2% above prior-session high → 'breakout'."""
    prior_high = 200.0
    entry_price = 203.0  # 1.5% above prior high — within 2% tolerance
    trade = _make_trade(
        open_ts=datetime(2026, 4, 3, 6, 45, 0),  # April 3 — prior day is April 2
        entry_price=entry_price,
    )
    candles = [
        # "Prior day" candle (April 2)
        _make_candle(datetime(2026, 4, 2, 9, 0, 0), 197.0, prior_high, 196.0, 199.0, volume=50000),
        # Current day candles (April 3)
        _make_candle(datetime(2026, 4, 3, 6, 30, 0), 201.0, 202.0, 200.5, 201.5, volume=30000),
        _make_candle(datetime(2026, 4, 3, 6, 40, 0), 201.5, 203.5, 201.0, 202.5, volume=20000),
    ]
    result = _location_tag(trade, candles)
    assert result == "breakout"


def test_location_breakout_gap_falls_through():
    """Entry >2% above prior-session high (gap-up) → NOT 'breakout'; uses intraday context."""
    prior_high = 198.0
    entry_price = 205.0  # 3.5% above prior high — gap-up, should not be 'breakout'
    trade = _make_trade(
        open_ts=datetime(2026, 4, 3, 6, 45, 0),
        entry_price=entry_price,
    )
    candles = [
        # "Prior day" candle (April 2)
        _make_candle(datetime(2026, 4, 2, 9, 0, 0), 195.0, prior_high, 194.0, 197.0, volume=50000),
        # Current day candles (April 3) — VWAP ~200, entry at 205 = 2.5% above VWAP
        _make_candle(datetime(2026, 4, 3, 6, 30, 0), 200.0, 203.0, 199.0, 202.0, volume=30000),
        _make_candle(datetime(2026, 4, 3, 6, 40, 0), 202.0, 204.0, 201.0, 203.0, volume=20000),
    ]
    result = _location_tag(trade, candles)
    assert result != "breakout"
    # Entry is 2.5% above VWAP → extension_from_vwap
    assert result == "extension_from_vwap"


def test_location_extension():
    """Entry > 1.5% from VWAP → 'extension_from_vwap'."""
    # VWAP ≈ 200; entry at 204 → 2% away
    entry_price = 204.0
    trade = _make_trade(
        open_ts=datetime(2026, 4, 2, 9, 0, 0),
        entry_price=entry_price,
    )
    candles = [
        _make_candle(datetime(2026, 4, 2, 6, 30, 0), 199.5, 200.5, 199.0, 200.0, volume=100000),
        _make_candle(datetime(2026, 4, 2, 8, 0, 0),  200.0, 202.0, 199.5, 200.0, volume=50000),
    ]
    result = _location_tag(trade, candles)
    assert result == "extension_from_vwap"


def test_location_mid_range():
    """Entry not near any key level → 'mid_range'."""
    entry_price = 200.0
    trade = _make_trade(
        open_ts=datetime(2026, 4, 2, 9, 0, 0),
        entry_price=entry_price,
    )
    # Session range: 190–210; entry is mid; VWAP ≈ 195 (entry is ~2.5% from VWAP)
    candles = [
        _make_candle(datetime(2026, 4, 2, 6, 30, 0), 194.0, 210.0, 190.0, 195.0, volume=100000),
        _make_candle(datetime(2026, 4, 2, 8, 0, 0),  195.0, 198.0, 194.0, 196.0, volume=50000),
    ]
    result = _location_tag(trade, candles)
    assert result == "mid_range"


# ---------------------------------------------------------------------------
# market_state
# ---------------------------------------------------------------------------


def _bars_trend_up() -> list:
    """10 bars of consistent higher highs + higher lows."""
    bars = []
    for i in range(10):
        base = 200.0 + i * 0.5
        bars.append(_make_candle(
            datetime(2026, 4, 2, 8, i, 0),
            base, base + 0.4, base - 0.1, base + 0.3,
        ))
    return bars


def test_market_trend():
    result = _market_state(_bars_trend_up())
    assert result == "trend"


def test_market_balance():
    """Very tight range → 'balance'."""
    bars = []
    base = 200.0
    for i in range(5):
        bars.append(_make_candle(
            datetime(2026, 4, 2, 8, i, 0),
            base, base + 0.1, base - 0.1, base + 0.05,
        ))
    result = _market_state(bars)
    assert result == "balance"


def test_market_compression():
    """Shrinking bar ranges → 'compression'."""
    bars = [
        _make_candle(datetime(2026, 4, 2, 8, 0, 0), 200.0, 203.0, 197.0, 200.0),  # range=6
        _make_candle(datetime(2026, 4, 2, 8, 1, 0), 200.0, 202.0, 198.5, 200.0),  # range=3.5
        _make_candle(datetime(2026, 4, 2, 8, 2, 0), 200.0, 201.0, 199.3, 200.0),  # range=1.7
    ]
    result = _market_state(bars)
    assert result == "compression"


def test_market_expansion():
    """Growing bar ranges → 'expansion'."""
    bars = [
        _make_candle(datetime(2026, 4, 2, 8, 0, 0), 200.0, 200.5, 199.8, 200.0),  # range=0.7
        _make_candle(datetime(2026, 4, 2, 8, 1, 0), 200.0, 201.5, 199.0, 200.0),  # range=2.5
        _make_candle(datetime(2026, 4, 2, 8, 2, 0), 200.0, 203.0, 197.5, 200.0),  # range=5.5
    ]
    result = _market_state(bars)
    assert result == "expansion"


def test_market_unclear_few_bars():
    """Fewer than 3 bars → 'unclear'."""
    bars = [
        _make_candle(datetime(2026, 4, 2, 8, 0, 0), 200.0, 201.0, 199.0, 200.0),
        _make_candle(datetime(2026, 4, 2, 8, 1, 0), 200.0, 201.5, 199.5, 200.5),
    ]
    result = _market_state(bars)
    assert result == "unclear"


# ---------------------------------------------------------------------------
# acceptance_type
# ---------------------------------------------------------------------------


def test_acceptance():
    """Price spends 2+ bars at level → 'acceptance'."""
    # location = vwap; level ≈ 200.0
    trade = _make_trade(
        direction="LONG",
        open_ts=datetime(2026, 4, 2, 9, 0, 0),
        entry_price=200.0,
    )
    # Candles: heavy volume at 200 to make VWAP ≈ 200; two bars holding near 200
    candles = [
        _make_candle(datetime(2026, 4, 2, 6, 30, 0), 200.0, 200.2, 199.8, 200.0, volume=500000),
        _make_candle(datetime(2026, 4, 2, 8, 58, 0), 200.0, 200.3, 199.9, 200.1),  # bar 1 at level
        _make_candle(datetime(2026, 4, 2, 8, 59, 0), 200.1, 200.3, 199.9, 200.0),  # bar 2 at level
    ]
    result = _acceptance_type(trade, candles, "vwap")
    assert result == "acceptance"


def test_rejection():
    """Price wick-touches level once then reverses → 'rejection'.

    VWAP ≈ 200. Price was below VWAP for many bars, then one bar wicks up to
    touch the 200 level (high reaches 200.1) but closes back down at 198.0.
    The next bar stays well below the level (high=197.5 < 199.6 = level-tol).
    There are 7 bars before the touch bar so the VWAP anchor is NOT in recent[-6:].
    """
    trade = _make_trade(
        direction="SHORT",
        open_ts=datetime(2026, 4, 2, 8, 0, 0),
        entry_price=197.0,
    )
    # Heavy anchor at 200 establishes VWAP ≈ 200
    # 6+ intermediate bars below VWAP keep the anchor outside recent[-6:]
    # 1 wick-touch bar (high reaches 200 zone, close stays below level)
    # Immediate reversal bar that does NOT test the level (high < level-tol = 199.6)
    candles = [
        _make_candle(datetime(2026, 4, 2, 6, 30, 0), 200.0, 200.2, 199.8, 200.0, volume=1000000),
        _make_candle(datetime(2026, 4, 2, 6, 31, 0), 197.0, 197.5, 196.5, 197.0, volume=1000),
        _make_candle(datetime(2026, 4, 2, 6, 32, 0), 197.0, 197.5, 196.5, 197.0, volume=1000),
        _make_candle(datetime(2026, 4, 2, 6, 33, 0), 197.0, 197.5, 196.5, 197.0, volume=1000),
        _make_candle(datetime(2026, 4, 2, 6, 34, 0), 197.0, 197.5, 196.5, 197.0, volume=1000),
        _make_candle(datetime(2026, 4, 2, 6, 35, 0), 197.0, 197.5, 196.5, 197.0, volume=1000),
        # touch bar: wick reaches 200.1, close=198.0 (NOT "close at level" — just wick)
        _make_candle(datetime(2026, 4, 2, 6, 36, 0), 197.5, 200.1, 197.0, 198.0),
        # reversal: high=199.0 < level-tol(≈199.6) → does NOT test level
        _make_candle(datetime(2026, 4, 2, 6, 37, 0), 198.5, 199.0, 196.0, 197.0),
    ]
    result = _acceptance_type(trade, candles, "vwap")
    assert result == "rejection"


def test_failed_breakout():
    """Price closes above level then closes back through → 'failed_breakout'.

    VWAP ≈ 200. One bar closes above level+tol (close=200.6). The next bar
    closes back below level+tol (close=200.0).
    """
    trade = _make_trade(
        direction="SHORT",
        open_ts=datetime(2026, 4, 2, 8, 0, 0),
        entry_price=199.0,
    )
    # Heavy anchor sets VWAP ≈ 200
    candles = [
        _make_candle(datetime(2026, 4, 2, 6, 30, 0), 200.0, 200.2, 199.8, 200.0, volume=1000000),
        # breaks above: close=200.6 > level+tol(200.4)
        _make_candle(datetime(2026, 4, 2, 6, 31, 0), 200.0, 201.0, 200.0, 200.6),
        # returns: close=200.0 <= level+tol(200.4)
        _make_candle(datetime(2026, 4, 2, 6, 32, 0), 200.6, 201.0, 199.5, 200.0),
        _make_candle(datetime(2026, 4, 2, 6, 33, 0), 200.0, 200.5, 198.5, 199.0),
    ]
    result = _acceptance_type(trade, candles, "vwap")
    assert result == "failed_breakout"


def test_unclear_acceptance():
    """Insufficient data → 'unclear'."""
    trade = _make_trade(open_ts=datetime(2026, 4, 2, 6, 31, 0))
    candles = [
        _make_candle(datetime(2026, 4, 2, 6, 30, 0), 200.0, 201.0, 199.0, 200.0),
    ]
    result = _acceptance_type(trade, candles, "vwap")
    assert result == "unclear"


# ---------------------------------------------------------------------------
# setup_quality
# ---------------------------------------------------------------------------


def test_setup_quality_max():
    """All 6 criteria met → 6.

    Criterion 4 (range potential ≥ 0.5%) and criterion 6 (VWAP not extended)
    are simultaneously satisfied when entry is EXACTLY 0.5% from VWAP:
      entry=201, vwap=200 → pct=0.005 exactly.
    vwap_condition rule: above_vwap if 0.001 < pct <= 0.005 → not extended ✓
    distance = 0.005 ≥ 0.005 ✓
    """
    trade = _make_trade(entry_price=201.0)
    vwap = 200.0  # exactly 0.5% away → above_vwap (not extended)
    score = _setup_quality("range_high", "trend", "acceptance", trade, vwap)
    assert score == 6


def test_setup_quality_minimum():
    """All bar-dependent criteria fail → minimum score is 1.

    Criteria 4 and 6 are mutually exclusive when vwap is present:
    - If dist < 0.5%: criterion 4 fails, criterion 6 passes (at_vwap/above/below) → 1 point
    - If dist > 0.5%: criterion 4 passes, criterion 6 fails (extended) → 1 point
    With location=mid_range, market=unclear, acceptance=unclear, and close vwap:
    score = 0+0+0+0+0+1 = 1 (only criterion 6 passes via at_vwap).
    """
    trade = _make_trade(entry_price=200.0)
    vwap = 200.1  # < 0.5% away → criterion 4 fails; at_vwap → criterion 6 passes
    score = _setup_quality("mid_range", "unclear", "unclear", trade, vwap)
    assert score == 1


def test_setup_quality_mid_range_penalty():
    """mid_range loses location point; all other criteria pass → score = 5.

    Using entry=201, vwap=200 (exactly 0.5% → above_vwap, not extended):
    score = 0 (mid_range) + 1 + 1 + 1 + 1 + 1 = 5.
    """
    trade = _make_trade(entry_price=201.0)
    vwap = 200.0  # exactly 0.5% away → criteria 4 & 6 both pass
    score = _setup_quality("mid_range", "trend", "acceptance", trade, vwap)
    # 0 (location) + 1 (market) + 1 (acceptance) + 1 (range) + 1 (volatility) + 1 (vwap) = 5
    assert score == 5


def test_setup_quality_vwap_extended_penalty():
    """extended_above loses VWAP alignment point; all other criteria pass → score = 5.

    entry=202, vwap=200 → pct=0.01 > 0.005 → extended_above → criterion 6 fails.
    But criterion 4 passes (dist=1% >= 0.5%) → score = 1+1+1+1+1+0 = 5.
    """
    trade = _make_trade(entry_price=202.0)
    vwap = 200.0  # 1% away → extended_above → loses vwap alignment point
    score = _setup_quality("range_high", "trend", "acceptance", trade, vwap)
    # Expected: 1+1+1+1+1+0=5
    assert score == 5


# ---------------------------------------------------------------------------
# decision_quality
# ---------------------------------------------------------------------------


def test_decision_high():
    """setup_quality>=5, allowed=Y, location!=mid_range, acceptance!=unclear → high_quality."""
    result = _decision_quality(5, "Y", "range_high", "acceptance")
    assert result == "high_quality"


def test_decision_medium():
    """setup_quality=4, no low_quality triggers → medium_quality."""
    result = _decision_quality(4, "Y", "range_high", "acceptance")
    assert result == "medium_quality"


def test_decision_low_sq():
    """setup_quality<=2 → low_quality."""
    result = _decision_quality(2, "Y", "range_high", "acceptance")
    assert result == "low_quality"


def test_decision_low_not_allowed():
    """trade_allowed=N → low_quality."""
    result = _decision_quality(5, "N", "range_high", "acceptance")
    assert result == "low_quality"


def test_decision_low_mid_range():
    """location=mid_range → low_quality."""
    result = _decision_quality(5, "Y", "mid_range", "acceptance")
    assert result == "low_quality"


def test_decision_low_unclear_acceptance():
    """acceptance=unclear → low_quality."""
    result = _decision_quality(5, "Y", "range_high", "unclear")
    assert result == "low_quality"


# ---------------------------------------------------------------------------
# trade_allowed
# ---------------------------------------------------------------------------


def test_oversize_blocked():
    """max_abs_position > 150 → 'N'."""
    trade = _make_trade(max_abs_pos=200)
    result = _trade_allowed(trade, [trade])
    assert result == "N"


def test_chasing_blocked():
    """Same-direction entry within 60s of a losing trade → 'N'."""
    loser = _make_trade(
        trade_id="LOSER",
        direction="LONG",
        open_ts=datetime(2026, 4, 2, 7, 0, 0),
        close_ts=datetime(2026, 4, 2, 7, 2, 0),
        net_pnl=-50.0,
        max_abs_pos=100,
    )
    chaser = _make_trade(
        trade_id="CHASER",
        direction="LONG",
        open_ts=datetime(2026, 4, 2, 7, 2, 30),  # 30s after loser close
        close_ts=datetime(2026, 4, 2, 7, 5, 0),
        net_pnl=0.0,
        max_abs_pos=100,
    )
    session = [loser, chaser]
    result = _trade_allowed(chaser, session)
    assert result == "N"


def test_clean_allowed():
    """Normal trade with no violations → 'Y'."""
    trade = _make_trade(
        trade_id="CLEAN",
        direction="LONG",
        open_ts=datetime(2026, 4, 2, 8, 0, 0),
        max_abs_pos=100,
    )
    result = _trade_allowed(trade, [trade])
    assert result == "Y"


def test_chasing_allowed_different_direction():
    """Opposite-direction entry after loss → still 'Y' (not same direction)."""
    loser = _make_trade(
        trade_id="LOSER",
        direction="LONG",
        open_ts=datetime(2026, 4, 2, 7, 0, 0),
        close_ts=datetime(2026, 4, 2, 7, 2, 0),
        net_pnl=-50.0,
        max_abs_pos=100,
    )
    short_entry = _make_trade(
        trade_id="SHORT_E",
        direction="SHORT",
        open_ts=datetime(2026, 4, 2, 7, 2, 30),
        close_ts=datetime(2026, 4, 2, 7, 5, 0),
        max_abs_pos=100,
    )
    result = _trade_allowed(short_entry, [loser, short_entry])
    assert result == "Y"


def test_chasing_allowed_winner_before():
    """Same-direction entry within 60s, but prior trade was a WIN → 'Y'."""
    winner = _make_trade(
        trade_id="WINNER",
        direction="LONG",
        open_ts=datetime(2026, 4, 2, 7, 0, 0),
        close_ts=datetime(2026, 4, 2, 7, 2, 0),
        net_pnl=50.0,
        max_abs_pos=100,
    )
    entry = _make_trade(
        trade_id="ENTRY",
        direction="LONG",
        open_ts=datetime(2026, 4, 2, 7, 2, 30),
        close_ts=datetime(2026, 4, 2, 7, 5, 0),
        max_abs_pos=100,
    )
    result = _trade_allowed(entry, [winner, entry])
    assert result == "Y"


# ---------------------------------------------------------------------------
# MAE / MFE
# ---------------------------------------------------------------------------


def test_mae_long():
    """LONG MAE = (entry - min_low) * qty."""
    trade = _make_trade(
        direction="LONG",
        open_ts=datetime(2026, 4, 2, 7, 0, 0),
        close_ts=datetime(2026, 4, 2, 7, 30, 0),
        entry_price=200.0,
        qty=100,
    )
    candles = [
        _make_candle(datetime(2026, 4, 2, 7, 0, 0),  200.0, 201.0, 198.0, 200.5),
        _make_candle(datetime(2026, 4, 2, 7, 15, 0), 200.5, 202.0, 197.5, 201.0),
        _make_candle(datetime(2026, 4, 2, 7, 30, 0), 201.0, 203.0, 199.0, 202.0),
    ]
    mae, _ = _mae_mfe(trade, candles)
    # entry=200; min_low=197.5; mae = (200-197.5)*100 = 250
    assert mae == pytest.approx(250.0)


def test_mae_short():
    """SHORT MAE = (max_high - entry) * qty."""
    trade = _make_trade(
        direction="SHORT",
        open_ts=datetime(2026, 4, 2, 7, 0, 0),
        close_ts=datetime(2026, 4, 2, 7, 30, 0),
        entry_price=200.0,
        qty=100,
    )
    candles = [
        _make_candle(datetime(2026, 4, 2, 7, 0, 0),  200.0, 202.0, 199.0, 200.5),
        _make_candle(datetime(2026, 4, 2, 7, 15, 0), 200.5, 203.0, 199.5, 200.0),
        _make_candle(datetime(2026, 4, 2, 7, 30, 0), 200.0, 201.0, 198.0, 199.0),
    ]
    mae, _ = _mae_mfe(trade, candles)
    # entry=200; max_high=203; mae = (203-200)*100 = 300
    assert mae == pytest.approx(300.0)


def test_mfe_long():
    """LONG MFE = (max_high - entry) * qty."""
    trade = _make_trade(
        direction="LONG",
        open_ts=datetime(2026, 4, 2, 7, 0, 0),
        close_ts=datetime(2026, 4, 2, 7, 30, 0),
        entry_price=200.0,
        qty=100,
    )
    candles = [
        _make_candle(datetime(2026, 4, 2, 7, 0, 0),  200.0, 204.0, 199.0, 202.0),
        _make_candle(datetime(2026, 4, 2, 7, 15, 0), 202.0, 206.0, 201.0, 205.0),
        _make_candle(datetime(2026, 4, 2, 7, 30, 0), 205.0, 206.0, 203.0, 204.0),
    ]
    _, mfe = _mae_mfe(trade, candles)
    # max_high=206; mfe = (206-200)*100 = 600
    assert mfe == pytest.approx(600.0)


def test_mfe_short():
    """SHORT MFE = (entry - min_low) * qty."""
    trade = _make_trade(
        direction="SHORT",
        open_ts=datetime(2026, 4, 2, 7, 0, 0),
        close_ts=datetime(2026, 4, 2, 7, 30, 0),
        entry_price=200.0,
        qty=100,
    )
    candles = [
        _make_candle(datetime(2026, 4, 2, 7, 0, 0),  200.0, 201.0, 196.0, 197.0),
        _make_candle(datetime(2026, 4, 2, 7, 15, 0), 197.0, 198.0, 194.0, 195.0),
        _make_candle(datetime(2026, 4, 2, 7, 30, 0), 195.0, 196.0, 193.0, 194.0),
    ]
    _, mfe = _mae_mfe(trade, candles)
    # min_low=193; mfe = (200-193)*100 = 700
    assert mfe == pytest.approx(700.0)


def test_mae_mfe_missing_bars():
    """No bars → (0.0, 0.0)."""
    trade = _make_trade()
    mae, mfe = _mae_mfe(trade, None)
    assert mae == 0.0
    assert mfe == 0.0


# ---------------------------------------------------------------------------
# Manual field preservation (round-trip through export)
# ---------------------------------------------------------------------------


def _make_workbook_with_full_headers() -> Workbook:
    """Return a workbook with all 28 headers in trades_derived."""
    wb = Workbook()
    ws = wb.create_sheet(TRADES_SHEET_NAME)
    for col, header in enumerate(EXPECTED_HEADERS, start=1):
        ws.cell(row=1, column=col, value=header)
    return wb


def test_execution_quality_preserved():
    """execution_quality written by user is preserved across re-exports."""
    wb = _make_workbook_with_full_headers()
    ws = wb[TRADES_SHEET_NAME]

    trade = _make_trade(trade_id="T1")
    # First export: no manual tags
    export_trades([trade], wb)

    # Simulate user manually entering execution_quality in Excel
    ws.cell(row=2, column=COL_EXEC_QUALITY, value="4")

    # Second export: must preserve "4"
    export_trades([trade], wb)
    assert ws.cell(row=2, column=COL_EXEC_QUALITY).value == "4"


def test_mistake_tag_preserved():
    """mistake_tag written by user is preserved across re-exports."""
    wb = _make_workbook_with_full_headers()
    ws = wb[TRADES_SHEET_NAME]

    trade = _make_trade(trade_id="T2")
    export_trades([trade], wb)

    # Simulate user entering mistake_tag
    ws.cell(row=2, column=COL_MISTAKE_TAG, value="chasing")

    export_trades([trade], wb)
    assert ws.cell(row=2, column=COL_MISTAKE_TAG).value == "chasing"


# ---------------------------------------------------------------------------
# compute_tags: fail-open with missing bars
# ---------------------------------------------------------------------------


def test_compute_tags_no_bars_fail_open(tmp_path, monkeypatch):
    """compute_tags returns tags (empty strings for bar-dependent) when no bar files."""
    monkeypatch.setattr(
        "domain.trading.journal.tag_engine._load_bars_from_db",
        lambda trade_date, symbol: None,
    )
    trade = _make_trade()
    result = compute_tags([trade], tmp_path)
    assert len(result) == 1
    t = result[0]
    assert t.setup_tag == ""
    assert t.location_tag == ""
    assert t.mae == 0.0
    assert t.mfe == 0.0
    # Non-bar tags still computed
    assert t.auction_state == "opening"  # 06:45 → opening
    assert t.trade_allowed in ("Y", "N")


def test_compute_tags_preserves_manual_fields(tmp_path):
    """compute_tags never overwrites execution_quality or mistake_tag."""
    trade = _make_trade(execution_quality="5", mistake_tag="chasing")
    result = compute_tags([trade], tmp_path)
    assert result[0].execution_quality == "5"
    assert result[0].mistake_tag == "chasing"


def test_compute_tags_with_bar_file(tmp_path):
    """compute_tags populates tags when bar file is present."""
    trade = _make_trade(
        direction="LONG",
        open_ts=datetime(2026, 4, 2, 8, 0, 0),
        close_ts=datetime(2026, 4, 2, 8, 30, 0),
        entry_price=200.0,
        qty=100,
    )
    # Write minimal bar file
    _write_bar_file(
        tmp_path, date(2026, 4, 2), "TSLA",
        [
            (datetime(2026, 4, 2, 6, 30, 0), 199.0, 200.5, 198.5, 199.5, 100000),
            (datetime(2026, 4, 2, 7, 0, 0),  199.5, 200.0, 199.0, 199.8, 50000),
            (datetime(2026, 4, 2, 7, 59, 0), 199.8, 200.2, 199.5, 200.0, 20000),
            (datetime(2026, 4, 2, 8, 0, 0),  200.0, 201.5, 199.0, 201.0, 15000),
            (datetime(2026, 4, 2, 8, 15, 0), 201.0, 202.0, 200.0, 201.5, 10000),
            (datetime(2026, 4, 2, 8, 30, 0), 201.5, 202.5, 200.5, 201.8, 8000),
        ],
    )
    result = compute_tags([trade], tmp_path)
    t = result[0]
    assert t.auction_state == "mid_day"
    assert isinstance(t.setup_quality, int)
    assert t.mae >= 0.0
    assert t.mfe >= 0.0
    assert t.trade_allowed in ("Y", "N")
