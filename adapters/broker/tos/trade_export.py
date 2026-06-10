"""
Export derived trades to the trades_derived Excel sheet.

Implements a clear-and-rewrite strategy: all data rows (> row 1) are deleted
before writing fresh trade data.  The header row is preserved exactly as it
exists in the template.

A fail-closed header validation is performed before writing: if the actual
header row does not match the expected schema, a ValueError is raised
immediately (no partial write occurs).

Column schema (28 columns):
  1: trade_id
  2: symbol
  3: side             ← LONG or SHORT
  4: open_timestamp
  5: close_timestamp
  6: total_quantity
  7: avg_entry_price
  8: avg_exit_price
  9: gross_pnl
 10: total_commission
 11: total_fees
 12: net_pnl
 13: holding_minutes
 14: max_abs_position
 15: auction_state
 16: setup_tag
 17: trade_allowed
 18: execution_quality   ← manual; preserved across runs
 19: location_tag
 20: market_state
 21: acceptance_type
 22: setup_quality
 23: vwap_condition
 24: entry_type
 25: mistake_tag         ← manual; preserved across runs
 26: decision_quality
 27: mae
 28: mfe

Precision rules (ROUND_HALF_UP):
  - 4 decimal places: total_quantity, avg_entry_price, avg_exit_price
  - 2 decimal places: gross_pnl, total_commission, total_fees, net_pnl, mae, mfe
  - Integer: holding_minutes, setup_quality

Timestamps are written as naive datetimes, consistent with the fills_clean
display-timezone convention used by import_to_excel.py.

Manual field preservation:
  Before clearing rows, execution_quality and mistake_tag are snapshotted by
  trade_id.  After auto-tag computation the manual values are merged back, so
  they survive clear-and-rewrite re-runs.
"""

import json
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import List, Optional

from openpyxl import Workbook
from openpyxl.worksheet.worksheet import Worksheet

from domain.trading.journal.models import Trade

DASHBOARD_SHEET_NAME = "dashboard"

# Fixed reference epoch for deterministic timedelta arithmetic on naive datetimes.
# Using timedelta avoids local-timezone ambiguity from datetime.timestamp().
_EPOCH = datetime(1900, 1, 1)


def _export_sort_key(trade: Trade):
    """Sort key for trades_derived export order.

    Primary:    close_timestamp descending  (newest trade first)
    Secondary:  open_timestamp  descending  (tie-break; newer open first)
    Tertiary:   trade_id        ascending   (deterministic lexicographic tie-break)

    All timestamp arithmetic uses timedelta from a fixed epoch so the result
    is identical regardless of the machine's local timezone.
    """
    close_secs = (
        (trade.close_timestamp - _EPOCH).total_seconds()
        if trade.close_timestamp else 0.0
    )
    open_secs = (
        (trade.open_timestamp - _EPOCH).total_seconds()
        if trade.open_timestamp else 0.0
    )
    return (-close_secs, -open_secs, trade.trade_id)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

TRADES_SHEET_NAME = "trades_derived"

# Canonical header row — must match the template exactly.
# Fail-closed if the actual workbook header does not match.
EXPECTED_HEADERS = [
    "trade_id",           # col 1
    "symbol",             # col 2
    "side",               # col 3
    "open_timestamp",     # col 4
    "close_timestamp",    # col 5
    "total_quantity",     # col 6
    "avg_entry_price",    # col 7
    "avg_exit_price",     # col 8
    "gross_pnl",          # col 9
    "total_commission",   # col 10
    "total_fees",         # col 11
    "net_pnl",            # col 12
    "holding_minutes",    # col 13
    "max_abs_position",   # col 14
    "auction_state",      # col 15
    "setup_tag",          # col 16
    "trade_allowed",      # col 17
    "execution_quality",  # col 18  (manual — preserved)
    "location_tag",       # col 19
    "market_state",       # col 20
    "acceptance_type",    # col 21
    "setup_quality",      # col 22
    "vwap_condition",     # col 23
    "entry_type",         # col 24
    "mistake_tag",        # col 25  (manual — preserved)
    "decision_quality",   # col 26
    "mae",                # col 27
    "mfe",                # col 28
    "vwap_at_entry",      # col 29
]

# Quantisation targets (ROUND_HALF_UP)
_QTY_PRICE_DP = Decimal("0.0001")   # 4dp: quantity, prices
_PNL_COST_DP  = Decimal("0.01")     # 2dp: pnl, commission, fees

# 1-based column indices (must stay in sync with EXPECTED_HEADERS)
_COL_TRADE_ID          = 1
_COL_SYMBOL            = 2
_COL_SIDE              = 3
_COL_OPEN_TIMESTAMP    = 4
_COL_CLOSE_TIMESTAMP   = 5
_COL_TOTAL_QUANTITY    = 6
_COL_AVG_ENTRY_PRICE   = 7
_COL_AVG_EXIT_PRICE    = 8
_COL_GROSS_PNL         = 9
_COL_TOTAL_COMMISSION  = 10
_COL_TOTAL_FEES        = 11
_COL_NET_PNL           = 12
_COL_HOLDING_MINUTES   = 13
_COL_MAX_ABS_POSITION  = 14

# Tag columns (cols 15–28)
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
COL_VWAP_AT_ENTRY    = 29


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _q4(value: Decimal) -> float:
    """Quantise to 4 decimal places (ROUND_HALF_UP) and return as float."""
    return float(value.quantize(_QTY_PRICE_DP, rounding=ROUND_HALF_UP))


def _q2(value: Decimal) -> float:
    """Quantise to 2 decimal places (ROUND_HALF_UP) and return as float."""
    return float(value.quantize(_PNL_COST_DP, rounding=ROUND_HALF_UP))


def _write_trade_row(ws: Worksheet, row: int, trade: Trade) -> None:
    """Write one Trade to the given row.  Column order matches EXPECTED_HEADERS."""
    ws.cell(row=row, column=_COL_TRADE_ID,        value=trade.trade_id)
    ws.cell(row=row, column=_COL_SYMBOL,           value=trade.symbol)
    ws.cell(row=row, column=_COL_SIDE,             value=trade.direction)   # "LONG" or "SHORT"
    ws.cell(row=row, column=_COL_OPEN_TIMESTAMP,   value=trade.open_timestamp)
    ws.cell(row=row, column=_COL_CLOSE_TIMESTAMP,  value=trade.close_timestamp)
    ws.cell(row=row, column=_COL_TOTAL_QUANTITY,   value=_q4(trade.total_quantity))
    ws.cell(row=row, column=_COL_AVG_ENTRY_PRICE,  value=_q4(trade.avg_entry_price))
    ws.cell(row=row, column=_COL_AVG_EXIT_PRICE,   value=_q4(trade.avg_exit_price))
    ws.cell(row=row, column=_COL_GROSS_PNL,        value=_q2(trade.gross_pnl))
    ws.cell(row=row, column=_COL_TOTAL_COMMISSION, value=_q2(trade.total_commission))
    ws.cell(row=row, column=_COL_TOTAL_FEES,       value=_q2(trade.total_fees))
    ws.cell(row=row, column=_COL_NET_PNL,          value=_q2(trade.net_pnl))
    ws.cell(row=row, column=_COL_HOLDING_MINUTES,   value=trade.holding_minutes)
    ws.cell(row=row, column=_COL_MAX_ABS_POSITION,  value=_q4(trade.max_abs_position))
    # Tag columns (15–28)
    ws.cell(row=row, column=COL_AUCTION_STATE,    value=trade.auction_state)
    ws.cell(row=row, column=COL_SETUP_TAG,        value=trade.setup_tag)
    ws.cell(row=row, column=COL_TRADE_ALLOWED,    value=trade.trade_allowed)
    ws.cell(row=row, column=COL_EXEC_QUALITY,     value=trade.execution_quality)
    ws.cell(row=row, column=COL_LOCATION_TAG,     value=trade.location_tag)
    ws.cell(row=row, column=COL_MARKET_STATE,     value=trade.market_state)
    ws.cell(row=row, column=COL_ACCEPTANCE_TYPE,  value=trade.acceptance_type)
    ws.cell(row=row, column=COL_SETUP_QUALITY,    value=trade.setup_quality)
    ws.cell(row=row, column=COL_VWAP_CONDITION,   value=trade.vwap_condition)
    ws.cell(row=row, column=COL_ENTRY_TYPE,       value=trade.entry_type)
    ws.cell(row=row, column=COL_MISTAKE_TAG,      value=trade.mistake_tag)
    ws.cell(row=row, column=COL_DECISION_QUALITY, value=trade.decision_quality)
    ws.cell(row=row, column=COL_MAE,              value=round(trade.mae, 2))
    ws.cell(row=row, column=COL_MFE,              value=round(trade.mfe, 2))
    ws.cell(row=row, column=COL_VWAP_AT_ENTRY,   value=round(trade.vwap_at_entry, 4))


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def export_trades(trades: List[Trade], wb: Workbook) -> None:
    """Write trades to the ``trades_derived`` sheet using clear-and-rewrite.

    Args:
        trades: List of ``Trade`` objects to write.
        wb: Open openpyxl Workbook (modified in-place; caller must save).

    Raises:
        ValueError: If ``trades_derived`` is missing from the workbook.
        ValueError: If the header row does not match ``EXPECTED_HEADERS``
                    (fail-closed — no data is written on mismatch).

    Notes:
        - Validates header row before any write (fail-closed).
        - Deletes all rows > 1 before writing (clears stale data).
        - Header row 1 is never modified.
        - ``trade.direction`` is written to the ``side`` column as "LONG"/"SHORT".
        - Timestamps written as-is (naive datetimes, consistent with fills_clean).
    """
    if TRADES_SHEET_NAME not in wb.sheetnames:
        raise ValueError(
            f"Sheet '{TRADES_SHEET_NAME}' not found in workbook. "
            f"Available sheets: {wb.sheetnames}"
        )

    ws: Worksheet = wb[TRADES_SHEET_NAME]

    # Fail-closed header validation.
    # Special case: if the sheet has the correct first 14 headers but blank headers
    # for columns 15+ (pre-A6 workbook), auto-write the new headers rather than
    # aborting. This is a one-time migration; subsequent runs will match exactly.
    actual_headers = [
        ws.cell(row=1, column=c).value
        for c in range(1, len(EXPECTED_HEADERS) + 1)
    ]
    pre_a6_headers = EXPECTED_HEADERS[:14] + [None] * (len(EXPECTED_HEADERS) - 14)
    pre_29_headers = EXPECTED_HEADERS[:28] + [None] * (len(EXPECTED_HEADERS) - 28)
    if actual_headers == pre_a6_headers:
        # One-time migration: pre-A6 workbook missing cols 15–29
        for col_idx, header in enumerate(EXPECTED_HEADERS[14:], start=15):
            ws.cell(row=1, column=col_idx).value = header
        actual_headers = EXPECTED_HEADERS  # now matches
    elif actual_headers == pre_29_headers:
        # One-time migration: post-A6 but pre-vwap_at_entry workbook missing col 29
        ws.cell(row=1, column=29).value = "vwap_at_entry"
        actual_headers = EXPECTED_HEADERS  # now matches
    if actual_headers != EXPECTED_HEADERS:
        raise ValueError(
            f"trades_derived header mismatch — aborting export.\n"
            f"Expected: {EXPECTED_HEADERS}\n"
            f"Actual:   {actual_headers}"
        )

    # Snapshot manual fields (execution_quality, mistake_tag) before clearing rows.
    # These are never overwritten by the pipeline; this preserves user-entered values
    # across clear-and-rewrite re-runs.
    preserved: dict = {}
    for data_row in ws.iter_rows(min_row=2, values_only=True):
        trade_id_val = data_row[0]  # col 1 = trade_id (0-indexed)
        if trade_id_val:
            exec_q = data_row[COL_EXEC_QUALITY - 1] or ""   # col 18 → index 17
            mistake = data_row[COL_MISTAKE_TAG - 1] or ""    # col 25 → index 24
            preserved[str(trade_id_val)] = {
                "execution_quality": str(exec_q),
                "mistake_tag":       str(mistake),
            }

    # Clear all data rows in reverse order to avoid row-index shift
    for row_idx in range(ws.max_row, 1, -1):
        ws.delete_rows(row_idx)

    # Sort: newest close_timestamp first, then newest open_timestamp, then trade_id asc
    sorted_trades = sorted(trades, key=_export_sort_key)

    # Merge preserved manual fields back into trades before writing
    merged_trades = []
    for trade in sorted_trades:
        saved = preserved.get(trade.trade_id, {})
        if saved:
            # Only restore if the trade object doesn't already have values set
            # (pipeline-computed values are always empty strings for manual fields)
            trade.execution_quality = saved.get("execution_quality", "") or trade.execution_quality
            trade.mistake_tag       = saved.get("mistake_tag", "") or trade.mistake_tag
        merged_trades.append(trade)

    # Write fresh trade rows starting at row 2
    for i, trade in enumerate(merged_trades, start=2):
        _write_trade_row(ws, i, trade)


def write_dashboard(trades: List[Trade], wb: Workbook, options_fills=None) -> None:
    """Populate the dashboard sheet with computed metrics from trades.

    Clears all rows after row 1 (title preserved) and rewrites metrics
    derived from the provided trade list.  Idempotent: running twice
    produces the same output.

    Metrics written:
      - Total Trades
      - Net P/L (all-time)
      - Win Rate (%)
      - Average R Multiple (N/A placeholder — requires trades_review stop data)
      - Latest Day P/L (P/L for the most recent trading day in the data)
      - Monthly P/L (one row per calendar month present in the data)
      - Yearly P/L (one row per calendar year present in the data)
      - All-Time P/L
      - Biggest Loss Days (top 5 worst days by P/L, worst first)
      - Biggest Gain Days (top 5 best days by P/L, best first)
      - Monthly P/L excluding top 5 loss days (shows what each month would look like
        without the worst 5 loss days globally)
      - First 5 Min vs Rest of Day (trade count, total P/L, win rate, avg P/L/trade
        for trades opened 06:30–06:34 vs all other trades)

    Args:
        trades: List of Trade objects (same list passed to export_trades).
        wb: Open openpyxl Workbook (modified in-place; caller must save).

    Raises:
        ValueError: If the dashboard sheet is missing from the workbook.
    """
    if DASHBOARD_SHEET_NAME not in wb.sheetnames:
        raise ValueError(
            f"Sheet '{DASHBOARD_SHEET_NAME}' not found in workbook. "
            f"Available sheets: {wb.sheetnames}"
        )

    ws = wb[DASHBOARD_SHEET_NAME]

    # Clear all data rows (> 1), preserving title in row 1
    for row_idx in range(ws.max_row, 1, -1):
        ws.delete_rows(row_idx)

    # Compute summary metrics
    net_pnls = [_q2(t.net_pnl) for t in trades]
    total_trades = len(net_pnls)
    total_net_pnl = round(sum(net_pnls), 2) if net_pnls else 0.0
    wins = sum(1 for p in net_pnls if p > 0)
    win_rate = round(wins / total_trades * 100, 1) if total_trades else 0.0

    # Group P/L by day, month, and year using close_timestamp
    daily: dict = {}
    daily_gross: dict = {}
    daily_commission: dict = {}
    daily_fees: dict = {}
    daily_count: dict[str, int] = {}
    monthly: dict = {}
    yearly: dict = {}
    for t in trades:
        if t.close_timestamp:
            day_key = t.close_timestamp.strftime("%Y-%m-%d")
            month_key = t.close_timestamp.strftime("%Y-%m")
            year_key = str(t.close_timestamp.year)
            pnl = _q2(t.net_pnl)
            gross = _q2(t.gross_pnl)
            commission = _q2(t.total_commission)
            fees = _q2(t.total_fees)
            daily[day_key] = round(daily.get(day_key, 0.0) + pnl, 2)
            daily_gross[day_key] = round(daily_gross.get(day_key, 0.0) + gross, 2)
            daily_commission[day_key] = round(daily_commission.get(day_key, 0.0) + commission, 2)
            daily_fees[day_key] = round(daily_fees.get(day_key, 0.0) + fees, 2)
            daily_count[day_key] = daily_count.get(day_key, 0) + 1
            monthly[month_key] = round(monthly.get(month_key, 0.0) + pnl, 2)
            yearly[year_key] = round(yearly.get(year_key, 0.0) + pnl, 2)

    latest_day = max(daily.keys()) if daily else None
    latest_day_pnl = daily[latest_day] if latest_day else 0.0
    latest_day_gross_pnl = daily_gross.get(latest_day, 0.0) if latest_day else 0.0
    latest_day_commission_total = daily_commission.get(latest_day, 0.0) if latest_day else 0.0
    latest_day_fees_total = daily_fees.get(latest_day, 0.0) if latest_day else 0.0
    latest_day_label = f"Latest Day P/L ({latest_day})" if latest_day else "Latest Day P/L"
    latest_day_gross_label = f"Latest Day Gross P/L ({latest_day})" if latest_day else "Latest Day Gross P/L"
    latest_day_commission_label = f"Latest Day Commissions ({latest_day})" if latest_day else "Latest Day Commissions"
    latest_day_fees_label = f"Latest Day Fees ({latest_day})" if latest_day else "Latest Day Fees"
    latest_day_count = daily_count.get(latest_day, 0) if latest_day else 0
    latest_day_count_label = f"Latest Day Trades ({latest_day})" if latest_day else "Latest Day Trades"

    # Average daily gain / average daily loss (computed before top-N removal)
    gain_day_pnls = [p for p in daily.values() if p > 0]
    loss_day_pnls = [p for p in daily.values() if p < 0]
    avg_daily_gain = round(sum(gain_day_pnls) / len(gain_day_pnls), 2) if gain_day_pnls else 0.0

    # Top 5 biggest loss days (worst first) and top 5 biggest gain days (best first)
    _TOP_N_DAYS = 5
    loss_days_sorted = sorted(
        ((d, p) for d, p in daily.items() if p < 0),
        key=lambda x: x[1],  # ascending: worst loss first
    )
    biggest_loss_days = loss_days_sorted[:_TOP_N_DAYS]
    biggest_loss_day_keys = {d for d, _ in biggest_loss_days}

    # Average daily loss excluding top-N worst days
    loss_day_pnls_excl = [p for d, p in daily.items() if p < 0 and d not in biggest_loss_day_keys]
    avg_daily_loss_excl = round(sum(loss_day_pnls_excl) / len(loss_day_pnls_excl), 2) if loss_day_pnls_excl else 0.0

    gain_days_sorted = sorted(
        ((d, p) for d, p in daily.items() if p > 0),
        key=lambda x: -x[1],  # descending: best gain first
    )
    biggest_gain_days = gain_days_sorted[:_TOP_N_DAYS]

    # Monthly P/L excluding trades that fell on any of the top-N loss days
    monthly_excl: dict = {}
    for t in trades:
        if t.close_timestamp:
            day_key = t.close_timestamp.strftime("%Y-%m-%d")
            if day_key in biggest_loss_day_keys:
                continue
            month_key = t.close_timestamp.strftime("%Y-%m")
            pnl = _q2(t.net_pnl)
            monthly_excl[month_key] = round(monthly_excl.get(month_key, 0.0) + pnl, 2)

    # Monthly P/L with top-N loss days capped at -$250 (loss replaced with cap, not excluded)
    _LOSS_CAP = -250.0
    monthly_capped: dict = dict(monthly_excl)
    for day, _ in biggest_loss_days:
        month_key = day[:7]  # "YYYY-MM"
        monthly_capped[month_key] = round(monthly_capped.get(month_key, 0.0) + _LOSS_CAP, 2)

    # First-5-minutes-of-day analysis.
    # "First 5 min" = trades opened between 06:30:00 and 06:34:59 (Pacific/display time).
    # This corresponds to the first 5 minutes after the 09:30 Eastern market open.
    _OPEN_HOUR = 6
    _OPEN_MIN_START = 30
    _OPEN_MIN_END = 35  # exclusive

    first5_trades = [
        t for t in trades
        if t.open_timestamp is not None
        and t.open_timestamp.hour == _OPEN_HOUR
        and _OPEN_MIN_START <= t.open_timestamp.minute < _OPEN_MIN_END
    ]
    first5_ids = {t.trade_id for t in first5_trades}
    other_trades = [t for t in trades if t.trade_id not in first5_ids]

    def _stats(subset: List[Trade]):
        """Return (count, total_pnl, win_rate_str, avg_pnl_str) for a trade subset."""
        if not subset:
            return 0, 0.0, "N/A", "N/A"
        pnls = [_q2(t.net_pnl) for t in subset]
        total = round(sum(pnls), 2)
        wins = sum(1 for p in pnls if p > 0)
        wr = round(wins / len(pnls) * 100, 1)
        avg = round(total / len(pnls), 2)
        return len(pnls), total, f"{wr}%", f"${avg:+.2f}/trade"

    f5_count, f5_pnl, f5_wr, f5_avg = _stats(first5_trades)
    ot_count, ot_pnl, ot_wr, ot_avg = _stats(other_trades)

    # Build (label, value) row list starting after title row
    rows: List[tuple] = [
        (None, None),
        ("Total Trades", total_trades),
        ("Net P/L", total_net_pnl),
        ("Win Rate", f"{win_rate}%"),
        ("Average R Multiple", "N/A \u2014 pending trades_review"),
        (latest_day_gross_label, latest_day_gross_pnl),
        (latest_day_commission_label, latest_day_commission_total),
        (latest_day_fees_label, latest_day_fees_total),
        (latest_day_label, latest_day_pnl),
        (latest_day_count_label, latest_day_count),
        ("Avg Daily Gain", f"${avg_daily_gain:+.2f}/day"),
        (f"Avg Daily Loss (excl. top {_TOP_N_DAYS} worst days)", f"${avg_daily_loss_excl:+.2f}/day"),
        (None, None),
        ("Monthly P/L", None),
    ]
    for month in sorted(monthly.keys()):
        rows.append((month, monthly[month]))
    rows.append((None, None))
    rows.append(("Yearly P/L", None))
    for year in sorted(yearly.keys()):
        rows.append((year, yearly[year]))
    rows.append((None, None))
    rows.append(("All-Time P/L", total_net_pnl))
    rows.append((None, None))
    rows.append((f"Biggest Loss Days (Top {_TOP_N_DAYS})", None))
    for day, pnl in biggest_loss_days:
        rows.append((day, pnl))
    rows.append((None, None))
    rows.append((f"Biggest Gain Days (Top {_TOP_N_DAYS})", None))
    for day, pnl in biggest_gain_days:
        rows.append((day, pnl))
    rows.append((None, None))
    rows.append((f"Monthly P/L (excl. top {_TOP_N_DAYS} loss days)", None))
    for month in sorted(monthly_excl.keys()):
        rows.append((month, monthly_excl[month]))
    rows.append((None, None))
    rows.append((f"Monthly P/L (top {_TOP_N_DAYS} loss days capped at -$250)", None))
    for month in sorted(monthly_capped.keys()):
        rows.append((month, monthly_capped[month]))
    rows.append((None, None))
    rows.append(("First 5 Min vs Rest of Day", None))
    rows.append(("  First 5 min — Trades", f5_count))
    rows.append(("  First 5 min — Total P/L", f5_pnl))
    rows.append(("  First 5 min — Win Rate", f5_wr))
    rows.append(("  First 5 min — Avg P/L/trade", f5_avg))
    rows.append(("  Rest of day — Trades", ot_count))
    rows.append(("  Rest of day — Total P/L", ot_pnl))
    rows.append(("  Rest of day — Win Rate", ot_wr))
    rows.append(("  Rest of day — Avg P/L/trade", ot_avg))

    # Options cash flow section (appended only when options_fills are provided)
    if options_fills:
        _HUNDRED = Decimal("100")
        options_net_all = 0.0
        options_contracts_all = 0
        options_daily: dict = {}

        for f in options_fills:
            if f.timestamp is None or f.price is None or f.quantity is None:
                continue
            premium = _q2(f.price * f.quantity * _HUNDRED)
            commission_val = _q2(f.commission) if f.commission is not None else 0.0
            fees_val = _q2(f.fees) if f.fees is not None else 0.0
            side_sign = 1 if (f.side or "").upper() == "SELL" else -1
            net = round(side_sign * premium - commission_val - fees_val, 2)
            day_key = f.timestamp.strftime("%Y-%m-%d")
            options_daily[day_key] = round(options_daily.get(day_key, 0.0) + net, 2)
            options_net_all = round(options_net_all + net, 2)
            options_contracts_all += int(f.quantity)

        latest_opts_day = max(options_daily.keys()) if options_daily else None
        latest_opts_pnl = options_daily[latest_opts_day] if latest_opts_day else 0.0
        latest_opts_label = (
            f"Options Latest Day Net Premium ({latest_opts_day})"
            if latest_opts_day else "Options Latest Day Net Premium"
        )

        rows.append((None, None))
        rows.append(("Options (cash flow basis)", None))
        rows.append(("Options Contracts Traded (all-time)", options_contracts_all))
        rows.append(("Options Net Premium (all-time)", options_net_all))
        rows.append((latest_opts_label, latest_opts_pnl))

    for i, (label, value) in enumerate(rows, start=2):
        ws.cell(row=i, column=1, value=label)
        ws.cell(row=i, column=2, value=value)


# ---------------------------------------------------------------------------
# _compute_summary — shared computation for write_dashboard + get_summary MCP
# ---------------------------------------------------------------------------


def _compute_summary(trades: List[Trade], options_fills: Optional[list] = None) -> dict:
    """Compute all dashboard metrics and return as a dict.

    Identical logic to write_dashboard() but returns a dict instead of
    writing to an Excel sheet.  get_summary() MCP tool calls this.
    """
    _TOP_N_DAYS = 5
    _LOSS_CAP = -250.0
    _OPEN_HOUR = 6
    _OPEN_MIN_START = 30
    _OPEN_MIN_END = 35

    net_pnls = [_q2(t.net_pnl) for t in trades]
    total_trades = len(net_pnls)
    total_net_pnl = round(sum(net_pnls), 2) if net_pnls else 0.0
    wins = sum(1 for p in net_pnls if p > 0)
    win_rate = round(wins / total_trades * 100, 1) if total_trades else 0.0

    daily: dict = {}
    daily_gross: dict = {}
    daily_commission: dict = {}
    daily_fees: dict = {}
    daily_count: dict = {}
    monthly: dict = {}
    yearly: dict = {}

    for t in trades:
        if t.close_timestamp:
            day_key = t.close_timestamp.strftime("%Y-%m-%d")
            month_key = t.close_timestamp.strftime("%Y-%m")
            year_key = str(t.close_timestamp.year)
            pnl = _q2(t.net_pnl)
            gross = _q2(t.gross_pnl)
            commission = _q2(t.total_commission)
            fees = _q2(t.total_fees)
            daily[day_key] = round(daily.get(day_key, 0.0) + pnl, 2)
            daily_gross[day_key] = round(daily_gross.get(day_key, 0.0) + gross, 2)
            daily_commission[day_key] = round(daily_commission.get(day_key, 0.0) + commission, 2)
            daily_fees[day_key] = round(daily_fees.get(day_key, 0.0) + fees, 2)
            daily_count[day_key] = daily_count.get(day_key, 0) + 1
            monthly[month_key] = round(monthly.get(month_key, 0.0) + pnl, 2)
            yearly[year_key] = round(yearly.get(year_key, 0.0) + pnl, 2)

    latest_day = max(daily.keys()) if daily else None
    latest_day_pnl = daily[latest_day] if latest_day else 0.0
    latest_day_gross_pnl = daily_gross.get(latest_day, 0.0) if latest_day else 0.0
    latest_day_commission_total = daily_commission.get(latest_day, 0.0) if latest_day else 0.0
    latest_day_fees_total = daily_fees.get(latest_day, 0.0) if latest_day else 0.0
    latest_day_count = daily_count.get(latest_day, 0) if latest_day else 0

    gain_day_pnls = [p for p in daily.values() if p > 0]
    avg_daily_gain = round(sum(gain_day_pnls) / len(gain_day_pnls), 2) if gain_day_pnls else 0.0

    loss_days_sorted = sorted(
        ((d, p) for d, p in daily.items() if p < 0),
        key=lambda x: x[1],
    )
    biggest_loss_days = loss_days_sorted[:_TOP_N_DAYS]
    biggest_loss_day_keys = {d for d, _ in biggest_loss_days}

    loss_day_pnls_excl = [p for d, p in daily.items() if p < 0 and d not in biggest_loss_day_keys]
    avg_daily_loss_excl = round(sum(loss_day_pnls_excl) / len(loss_day_pnls_excl), 2) if loss_day_pnls_excl else 0.0

    gain_days_sorted = sorted(
        ((d, p) for d, p in daily.items() if p > 0),
        key=lambda x: -x[1],
    )
    biggest_gain_days = gain_days_sorted[:_TOP_N_DAYS]

    monthly_excl: dict = {}
    for t in trades:
        if t.close_timestamp:
            day_key = t.close_timestamp.strftime("%Y-%m-%d")
            if day_key in biggest_loss_day_keys:
                continue
            month_key = t.close_timestamp.strftime("%Y-%m")
            pnl = _q2(t.net_pnl)
            monthly_excl[month_key] = round(monthly_excl.get(month_key, 0.0) + pnl, 2)

    monthly_capped: dict = dict(monthly_excl)
    for day, _ in biggest_loss_days:
        month_key = day[:7]
        monthly_capped[month_key] = round(monthly_capped.get(month_key, 0.0) + _LOSS_CAP, 2)

    first5_trades = [
        t for t in trades
        if t.open_timestamp is not None
        and t.open_timestamp.hour == _OPEN_HOUR
        and _OPEN_MIN_START <= t.open_timestamp.minute < _OPEN_MIN_END
    ]
    first5_ids = {t.trade_id for t in first5_trades}
    other_trades = [t for t in trades if t.trade_id not in first5_ids]

    def _stats(subset: List[Trade]):
        if not subset:
            return 0, 0.0, "N/A", "N/A"
        pnls = [_q2(t.net_pnl) for t in subset]
        total = round(sum(pnls), 2)
        wns = sum(1 for p in pnls if p > 0)
        wr = round(wns / len(pnls) * 100, 1)
        avg = round(total / len(pnls), 2)
        return len(pnls), total, f"{wr}%", f"${avg:+.2f}/trade"

    f5_count, f5_pnl, f5_wr, f5_avg = _stats(first5_trades)
    ot_count, ot_pnl, ot_wr, ot_avg = _stats(other_trades)

    summary = {
        "total_trades": total_trades,
        "total_net_pnl": total_net_pnl,
        "win_rate": f"{win_rate}%",
        "latest_day": latest_day,
        "latest_day_pnl": latest_day_pnl,
        "latest_day_gross_pnl": latest_day_gross_pnl,
        "latest_day_commissions": latest_day_commission_total,
        "latest_day_fees": latest_day_fees_total,
        "latest_day_trade_count": latest_day_count,
        "avg_daily_gain": f"${avg_daily_gain:+.2f}/day",
        f"avg_daily_loss_excl_top_{_TOP_N_DAYS}_worst_days": f"${avg_daily_loss_excl:+.2f}/day",
        "monthly_pnl": {k: monthly[k] for k in sorted(monthly.keys())},
        "yearly_pnl": {k: yearly[k] for k in sorted(yearly.keys())},
        "all_time_pnl": total_net_pnl,
        f"biggest_loss_days_top_{_TOP_N_DAYS}": [{"date": d, "pnl": p} for d, p in biggest_loss_days],
        f"biggest_gain_days_top_{_TOP_N_DAYS}": [{"date": d, "pnl": p} for d, p in biggest_gain_days],
        f"monthly_pnl_excl_top_{_TOP_N_DAYS}_loss_days": {k: monthly_excl[k] for k in sorted(monthly_excl.keys())},
        f"monthly_pnl_top_{_TOP_N_DAYS}_loss_days_capped_at_-250": {k: monthly_capped[k] for k in sorted(monthly_capped.keys())},
        "first_5_min": {
            "trade_count": f5_count,
            "total_pnl": f5_pnl,
            "win_rate": f5_wr,
            "avg_pnl_per_trade": f5_avg,
        },
        "rest_of_day": {
            "trade_count": ot_count,
            "total_pnl": ot_pnl,
            "win_rate": ot_wr,
            "avg_pnl_per_trade": ot_avg,
        },
    }

    if options_fills:
        _HUNDRED = Decimal("100")
        options_net_all = 0.0
        options_contracts_all = 0
        options_daily: dict = {}

        for f in options_fills:
            if f.timestamp is None or f.price is None or f.quantity is None:
                continue
            premium = _q2(f.price * f.quantity * _HUNDRED)
            commission_val = _q2(f.commission) if f.commission is not None else 0.0
            fees_val = _q2(f.fees) if f.fees is not None else 0.0
            side_sign = 1 if (f.side or "").upper() == "SELL" else -1
            net = round(side_sign * premium - commission_val - fees_val, 2)
            day_key = f.timestamp.strftime("%Y-%m-%d")
            options_daily[day_key] = round(options_daily.get(day_key, 0.0) + net, 2)
            options_net_all = round(options_net_all + net, 2)
            options_contracts_all += int(f.quantity)

        latest_opts_day = max(options_daily.keys()) if options_daily else None
        latest_opts_pnl = options_daily[latest_opts_day] if latest_opts_day else 0.0

        summary["options"] = {
            "contracts_traded_all_time": options_contracts_all,
            "net_premium_all_time": options_net_all,
            "latest_day": latest_opts_day,
            "latest_day_net_premium": latest_opts_pnl,
        }

    return summary


# ---------------------------------------------------------------------------
# SQLite dual-write
# ---------------------------------------------------------------------------


def export_trades_to_db(trades: List[Trade], date: str) -> None:
    """Write derived trades to the SQLite ``trades`` table.

    Strategy:
      1. Snapshot manual fields (execution_quality, mistake_tag) for the date.
      2. DELETE all trades WHERE date = date.
      3. INSERT all new trades for the date.
      4. Restore manual fields via UPDATE for matching trade_ids.

    Args:
        trades: All derived trades for *date* (not all-time).
        date:   YYYY-MM-DD string used to scope the delete.
    """
    from sqlalchemy.exc import IntegrityError
    from core_os.db.engine import SessionLocal
    from core_os.db.models import TradeRecord

    session = SessionLocal()
    try:
        # 1. Snapshot manual fields
        existing = session.query(TradeRecord).filter(TradeRecord.date == date).all()
        manual_snapshot: dict[str, dict] = {
            r.trade_id: {
                "execution_quality": r.execution_quality,
                "mistake_tag": r.mistake_tag,
            }
            for r in existing
        }

        # 2. Delete existing trades for date
        session.query(TradeRecord).filter(TradeRecord.date == date).delete()
        session.flush()

        # 3. Insert new trades
        for trade in trades:
            record = TradeRecord(
                trade_id=trade.trade_id,
                date=date,
                symbol=trade.symbol,
                direction=trade.direction,
                open_timestamp=trade.open_timestamp,
                close_timestamp=trade.close_timestamp,
                total_quantity=float(_q4(trade.total_quantity)),
                avg_entry_price=float(_q4(trade.avg_entry_price)),
                avg_exit_price=float(_q4(trade.avg_exit_price)),
                gross_pnl=float(_q2(trade.gross_pnl)),
                total_commission=float(_q2(trade.total_commission)),
                total_fees=float(_q2(trade.total_fees)),
                net_pnl=float(_q2(trade.net_pnl)),
                holding_minutes=trade.holding_minutes,
                max_abs_position=float(_q4(trade.max_abs_position)),
                entry_fill_ids=json.dumps(trade.entry_fill_ids),
                exit_fill_ids=json.dumps(trade.exit_fill_ids),
                auction_state=trade.auction_state or "",
                setup_tag=trade.setup_tag or "",
                trade_allowed=trade.trade_allowed or "",
                location_tag=trade.location_tag or "",
                market_state=trade.market_state or "",
                acceptance_type=trade.acceptance_type or "",
                setup_quality=trade.setup_quality or 0,
                vwap_condition=trade.vwap_condition or "",
                entry_type=trade.entry_type or "",
                decision_quality=trade.decision_quality or "",
                mae=round(trade.mae, 2),
                mfe=round(trade.mfe, 2),
                vwap_at_entry=round(trade.vwap_at_entry, 4),
                # Manual fields: restore from snapshot, then fall back to trade object value
                execution_quality=None,
                mistake_tag=None,
            )
            try:
                with session.begin_nested():
                    session.add(record)
            except IntegrityError:
                pass  # duplicate trade_id — skip

        session.flush()

        # 4. Restore manual fields
        for trade in trades:
            saved = manual_snapshot.get(trade.trade_id, {})
            eq = saved.get("execution_quality") or (trade.execution_quality or None)
            mt = saved.get("mistake_tag") or (trade.mistake_tag or None)
            if eq or mt:
                rec = session.query(TradeRecord).filter(TradeRecord.trade_id == trade.trade_id).first()
                if rec:
                    if eq:
                        rec.execution_quality = eq
                    if mt:
                        rec.mistake_tag = mt

        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
