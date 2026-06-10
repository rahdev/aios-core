"""
Unit tests for validate_daily_flat() in scripts/journal_derive_trades.py.

Tests cover:
  - Flat day (BUY + SELL same day) passes without output
  - Non-flat day (BUY with no matching SELL) prints WARNING (no exception)
  - Multiple days both flat → passes
  - First day ends open; day 2 closes → WARNING mentions day 1 date and symbol
  - Multi-symbol: one flat, one not → only non-flat symbol in WARNING
  - Empty fill list → passes (nothing to validate)
  - Short position open at EOD → WARNING (negative position, no exception)
"""

from datetime import datetime
from decimal import Decimal
from io import StringIO
from contextlib import redirect_stdout

import pytest

from domain.trading.journal.models import Fill
from scripts.journal_derive_trades import validate_daily_flat


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_fill(
    ts: datetime,
    symbol: str,
    side: str,
    qty: str = "100",
) -> Fill:
    """Construct a minimal Fill for validator testing."""
    return Fill(
        timestamp=ts,
        symbol=symbol,
        side=side,
        quantity=Decimal(qty),
        price=Decimal("200.00"),
        commission=None,
        fees=None,
    )


# Convenience timestamps for day 1 (2026-01-15) and day 2 (2026-01-16)
_D1_OPEN  = datetime(2026, 1, 15, 9, 30, 0)
_D1_MID   = datetime(2026, 1, 15, 12, 0, 0)
_D1_CLOSE = datetime(2026, 1, 15, 15, 59, 0)

_D2_OPEN  = datetime(2026, 1, 16, 9, 30, 0)
_D2_CLOSE = datetime(2026, 1, 16, 15, 59, 0)


# ---------------------------------------------------------------------------
# Passing cases
# ---------------------------------------------------------------------------


def test_validate_flat_passes():
    """BUY 100 then SELL 100 on same day → no exception."""
    fills = [
        _make_fill(_D1_OPEN,  "TSLA", "BUY",  "100"),
        _make_fill(_D1_CLOSE, "TSLA", "SELL", "100"),
    ]
    validate_daily_flat(fills)  # must not raise


def test_validate_multi_day_both_flat():
    """Two separate days, each individually flat → passes."""
    fills = [
        _make_fill(_D1_OPEN,  "TSLA", "BUY",  "100"),
        _make_fill(_D1_CLOSE, "TSLA", "SELL", "100"),
        _make_fill(_D2_OPEN,  "TSLA", "BUY",  "50"),
        _make_fill(_D2_CLOSE, "TSLA", "SELL", "50"),
    ]
    validate_daily_flat(fills)  # must not raise


def test_validate_empty_passes():
    """Empty fill list raises no exception."""
    validate_daily_flat([])  # must not raise


def test_validate_multi_symbol_both_flat():
    """Two symbols, both flat same day → passes."""
    fills = [
        _make_fill(_D1_OPEN,  "TSLA", "BUY",  "100"),
        _make_fill(_D1_MID,   "AAPL", "BUY",  "50"),
        _make_fill(_D1_CLOSE, "TSLA", "SELL", "100"),
        _make_fill(_D1_CLOSE, "AAPL", "SELL", "50"),
    ]
    validate_daily_flat(fills)  # must not raise


# ---------------------------------------------------------------------------
# Warning cases (non-flat days — no exception raised, WARNING printed)
# ---------------------------------------------------------------------------


def test_validate_nonflat_prints_warning():
    """BUY 100 with no matching SELL → WARNING printed mentioning the date."""
    fills = [
        _make_fill(_D1_OPEN, "TSLA", "BUY", "100"),
    ]
    buf = StringIO()
    with redirect_stdout(buf):
        validate_daily_flat(fills)  # must NOT raise
    assert "2026-01-15" in buf.getvalue()


def test_validate_nonflat_warning_includes_symbol():
    """WARNING output includes the non-flat symbol."""
    fills = [
        _make_fill(_D1_OPEN, "TSLA", "BUY", "100"),
    ]
    buf = StringIO()
    with redirect_stdout(buf):
        validate_daily_flat(fills)
    assert "TSLA" in buf.getvalue()


def test_validate_first_day_fails():
    """Day 1 ends open (no SELL); day 2 closes — WARNING mentions day 1."""
    fills = [
        _make_fill(_D1_OPEN,  "TSLA", "BUY",  "100"),   # day 1: open, never closed
        _make_fill(_D2_CLOSE, "TSLA", "SELL", "100"),   # day 2: closes the position
    ]
    buf = StringIO()
    with redirect_stdout(buf):
        validate_daily_flat(fills)  # must NOT raise
    assert "2026-01-15" in buf.getvalue()


def test_validate_multi_symbol_one_fails():
    """TSLA is flat; AAPL is not — only AAPL should appear in the WARNING."""
    fills = [
        _make_fill(_D1_OPEN,  "TSLA", "BUY",  "100"),
        _make_fill(_D1_CLOSE, "TSLA", "SELL", "100"),   # TSLA: flat
        _make_fill(_D1_OPEN,  "AAPL", "BUY",  "50"),    # AAPL: open, no close
    ]
    buf = StringIO()
    with redirect_stdout(buf):
        validate_daily_flat(fills)  # must NOT raise
    output = buf.getvalue()
    assert "AAPL" in output
    assert "TSLA" not in output


def test_validate_short_position_fails():
    """SELL 100 with no matching BUY (negative position at EOD) → WARNING printed."""
    fills = [
        _make_fill(_D1_OPEN, "TSLA", "SELL", "100"),
    ]
    buf = StringIO()
    with redirect_stdout(buf):
        validate_daily_flat(fills)  # must NOT raise
    assert "TSLA" in buf.getvalue()
