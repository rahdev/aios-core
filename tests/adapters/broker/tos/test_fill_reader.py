"""
Unit tests for the fill_reader adapter — stock_only filtering.

Tests cover:
  - STOCK-only mode filters out non-STOCK spread rows
  - STOCK-only mode returns all rows when all are STOCK
  - STOCK-only mode returns empty list when no STOCK rows
  - STOCK-only mode raises ValueError when raw_spread header is absent
  - Default mode (stock_only=False) returns all rows regardless of spread
"""

from datetime import datetime
from decimal import Decimal

import pytest
from openpyxl import Workbook

from adapters.broker.tos.fill_reader import FILLS_SHEET_NAME, read_fills


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# Canonical column headers for fills_clean (positionally significant for reader)
_CANONICAL_HEADERS = [
    "timestamp",
    "symbol",
    "side",
    "quantity",
    "price",
    "commission",
    "fees",
    "broker",
    "account",
    "order_id",
    "external_trade_id",
]

# Raw spread header placed at column 12 (just after the 11 canonical columns)
_RAW_SPREAD_COL = 12


def _make_ws(spreads: list, include_spread_header: bool = True):
    """Return a fills_clean worksheet with one data row per entry in *spreads*.

    Each data row is a minimal valid fill (timestamp, symbol, side populated;
    other fields left empty).  The raw_spread value for each row is taken from
    the corresponding entry in *spreads*.

    Args:
        spreads: List of spread values (e.g. ["STOCK", "SINGLE"]).
        include_spread_header: When False, the raw_spread column header is
            omitted from row 1 (used to test the fail-closed path).
    """
    wb = Workbook()
    ws = wb.create_sheet(FILLS_SHEET_NAME)

    # Header row — canonical columns
    for col, hdr in enumerate(_CANONICAL_HEADERS, start=1):
        ws.cell(row=1, column=col, value=hdr)

    # Optionally add raw_spread header
    if include_spread_header:
        ws.cell(row=1, column=_RAW_SPREAD_COL, value="raw_spread")

    # Data rows
    for i, spread in enumerate(spreads, start=2):
        ts = datetime(2026, 1, 15, 9 + (i - 2), 30, 0)
        ws.cell(row=i, column=1, value=ts)         # timestamp (col A)
        ws.cell(row=i, column=2, value="TSLA")     # symbol    (col B)
        ws.cell(row=i, column=3, value="BUY")      # side      (col C)
        ws.cell(row=i, column=4, value=100)        # quantity  (col D)
        ws.cell(row=i, column=5, value=200.0)      # price     (col E)
        ws.cell(row=i, column=_RAW_SPREAD_COL, value=spread)

    return ws


# ---------------------------------------------------------------------------
# stock_only=True — filtering behaviour
# ---------------------------------------------------------------------------


def test_stock_only_filters_options():
    """Only the STOCK row is returned when sheet has STOCK + SINGLE rows."""
    ws = _make_ws(["STOCK", "SINGLE"])

    fills = read_fills(ws, stock_only=True)

    assert len(fills) == 1
    # The returned fill should correspond to the STOCK row (first data row)
    assert fills[0].timestamp == datetime(2026, 1, 15, 9, 30, 0)


def test_stock_only_returns_all_stock():
    """When all rows are STOCK, all fills are returned."""
    ws = _make_ws(["STOCK", "STOCK", "STOCK"])

    fills = read_fills(ws, stock_only=True)

    assert len(fills) == 3


def test_stock_only_no_stock_rows():
    """When no rows have raw_spread == 'STOCK', the result is an empty list."""
    ws = _make_ws(["SINGLE", "VERTICAL", "COVERED"])

    fills = read_fills(ws, stock_only=True)

    assert fills == []


def test_stock_only_missing_raw_spread_raises():
    """ValueError is raised when raw_spread header is absent and stock_only=True."""
    ws = _make_ws(["STOCK"], include_spread_header=False)

    with pytest.raises(ValueError, match="raw_spread"):
        read_fills(ws, stock_only=True)


# ---------------------------------------------------------------------------
# Default mode (stock_only=False)
# ---------------------------------------------------------------------------


def test_read_fills_default_returns_all():
    """Default call (stock_only=False) returns all rows regardless of spread."""
    ws = _make_ws(["STOCK", "SINGLE", "VERTICAL"])

    fills = read_fills(ws)  # no stock_only argument

    # All three data rows should be returned
    assert len(fills) == 3
