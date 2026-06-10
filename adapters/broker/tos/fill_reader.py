"""
Read canonical fills from the fills_clean Excel sheet or the SQLite fills table.

Reads columns A–K (the canonical Fill fields populated by Phase A2) and
returns a list of Fill domain objects.  The inverse of the write path in
import_to_excel.py — no broker-specific parsing occurs here.

Timestamps are stored in fills_clean as naive datetimes in the
America/Los_Angeles display timezone (as written by import_to_excel.py).
They are returned as-is; the FIFO engine only requires comparable timestamps
within a single run, and all fills share the same timezone convention.

When ``stock_only=True`` is passed to ``read_fills``, only rows whose
``raw_spread`` column (a raw TOS column stored in fills_clean beyond column K)
equals ``"STOCK"`` (case-insensitive) are returned.  All other spread types
(SINGLE, VERTICAL, etc.) are silently skipped.  Option rows are never deleted
from the sheet — filtering happens at read time only.

``read_fills_from_db(date=None, stock_only=True)`` reads from the SQLite fills
table instead of xlsx — same domain model returned, same stock_only semantics.
"""

import logging
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional

from openpyxl.worksheet.worksheet import Worksheet

from domain.trading.journal.models import Fill

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

FILLS_SHEET_NAME = "fills_clean"

# 1-based column indices matching the fills_clean layout (columns A–K)
_COL_TIMESTAMP         = 1   # A
_COL_SYMBOL            = 2   # B
_COL_SIDE              = 3   # C
_COL_QUANTITY          = 4   # D
_COL_PRICE             = 5   # E
_COL_COMMISSION        = 6   # F
_COL_FEES              = 7   # G
_COL_BROKER            = 8   # H
_COL_ACCOUNT           = 9   # I
_COL_ORDER_ID          = 10  # J
_COL_EXTERNAL_TRADE_ID = 11  # K


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _to_decimal(value) -> Optional[Decimal]:
    """Convert a cell value to Decimal, or None if absent/non-numeric."""
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _cell(ws: Worksheet, row: int, col: int):
    """Return the value of a cell, or None."""
    return ws.cell(row=row, column=col).value


def _find_col_by_header(ws: Worksheet, header: str) -> Optional[int]:
    """Return 1-based column index of ``header`` in row 1, or None if absent."""
    for col in range(1, ws.max_column + 1):
        if ws.cell(row=1, column=col).value == header:
            return col
    return None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def read_fills(ws: Worksheet, stock_only: bool = False) -> List[Fill]:
    """Read canonical columns A–K from a fills_clean worksheet.

    Args:
        ws: An openpyxl Worksheet for the fills_clean sheet.
        stock_only: When ``True``, only rows where the ``raw_spread`` raw
            column equals ``"STOCK"`` (case-insensitive) are returned.
            All other spread types (SINGLE, VERTICAL, etc.) are skipped.
            Option rows are never modified in the sheet.

    Returns:
        List of ``Fill`` objects in sheet row order (row 1 header skipped).
        Rows with a missing timestamp or symbol are silently skipped.

    Raises:
        ValueError: If ``stock_only=True`` but ``raw_spread`` is not found
            in the header row (row 1).  This indicates fills_clean was not
            populated by ``import_to_excel.py`` and raw columns are absent.

    Notes:
        - Timestamps are returned as naive datetimes (LA display timezone).
        - commission and fees are returned as Decimal if present, else None.
        - quantity and price are returned as Decimal if present, else None.
    """
    spread_col: Optional[int] = _find_col_by_header(ws, "raw_spread")
    if stock_only and spread_col is None:
        raise ValueError(
            "stock_only=True but 'raw_spread' column not found in "
            "fills_clean header row. Re-run import to populate raw columns."
        )

    fills: List[Fill] = []
    excluded_counts: Dict[str, int] = defaultdict(int)

    for row_idx in range(2, ws.max_row + 1):
        timestamp = _cell(ws, row_idx, _COL_TIMESTAMP)
        symbol = _cell(ws, row_idx, _COL_SYMBOL)

        # Skip rows without the two required fields
        if timestamp is None or symbol is None:
            continue
        if not isinstance(timestamp, datetime):
            continue
        if not str(symbol).strip():
            continue

        side_raw = _cell(ws, row_idx, _COL_SIDE)
        if not side_raw:
            continue

        spread_val = _cell(ws, row_idx, spread_col) if spread_col else None
        spread_str = str(spread_val or "").strip()

        if stock_only and spread_str.upper() != "STOCK":
            excluded_counts[spread_str or "(empty)"] += 1
            continue

        fills.append(Fill(
            timestamp=timestamp,
            symbol=str(symbol).strip(),
            side=str(side_raw).strip(),
            quantity=_to_decimal(_cell(ws, row_idx, _COL_QUANTITY)),
            price=_to_decimal(_cell(ws, row_idx, _COL_PRICE)),
            commission=_to_decimal(_cell(ws, row_idx, _COL_COMMISSION)),
            fees=_to_decimal(_cell(ws, row_idx, _COL_FEES)),
            broker=_cell(ws, row_idx, _COL_BROKER),
            account=_cell(ws, row_idx, _COL_ACCOUNT),
            order_id=_cell(ws, row_idx, _COL_ORDER_ID),
            external_trade_id=_cell(ws, row_idx, _COL_EXTERNAL_TRADE_ID),
            raw_spread=spread_str if spread_str else None,
        ))

    if excluded_counts:
        logger.info("Excluded rows by raw_spread: %s", dict(excluded_counts))

    return fills


# ---------------------------------------------------------------------------
# SQLite reader
# ---------------------------------------------------------------------------


def read_fills_from_db(
    date: Optional[str] = None,
    stock_only: bool = True,
) -> List[Fill]:
    """Read canonical fills from the SQLite ``fills`` table.

    Args:
        date: YYYY-MM-DD string to filter by, or None for all fills.
        stock_only: When True (default), only return rows where raw_spread
            equals "STOCK" (case-insensitive).  Matches read_fills() semantics.

    Returns:
        List of Fill domain objects in timestamp order.
    """
    from core_os.db.engine import SessionLocal
    from core_os.db.models import FillRecord

    session = SessionLocal()
    excluded_counts: Dict[str, int] = defaultdict(int)
    try:
        query = session.query(FillRecord)
        if date is not None:
            query = query.filter(FillRecord.date == date)
        query = query.order_by(FillRecord.timestamp)
        rows = query.all()
    finally:
        session.close()

    fills: List[Fill] = []
    for row in rows:
        if not row.symbol or not row.side:
            continue

        spread_str = (row.raw_spread or "").strip()
        if stock_only and spread_str.upper() != "STOCK":
            excluded_counts[spread_str or "(empty)"] += 1
            continue

        fills.append(Fill(
            timestamp=row.timestamp,
            symbol=row.symbol,
            side=row.side,
            quantity=Decimal(str(row.quantity)) if row.quantity is not None else None,
            price=Decimal(str(row.price)) if row.price is not None else None,
            commission=Decimal(str(row.commission)) if row.commission is not None else None,
            fees=Decimal(str(row.fees)) if row.fees is not None else None,
            broker=row.broker,
            account=row.account,
            order_id=row.order_id,
            external_trade_id=row.fill_id,
            raw_spread=spread_str if spread_str else None,
        ))

    if excluded_counts:
        logger.info("read_fills_from_db excluded rows by raw_spread: %s", dict(excluded_counts))

    return fills
