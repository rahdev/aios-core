"""
Unit tests for the trade_export adapter.

Tests cover:
  - Fail-closed: ValueError when trades_derived sheet is missing
  - Fail-closed: ValueError when header row does not match EXPECTED_HEADERS
  - Clear-and-rewrite: second export replaces first, no stale rows
  - side column written correctly (LONG / SHORT)
  - Decimal quantisation (4dp for qty/price, 2dp for pnl/costs)
  - Header row 1 is preserved after clear-and-rewrite
  - Column order including new side column at position 3
"""

from decimal import Decimal
from datetime import datetime

import pytest
from openpyxl import Workbook

from adapters.broker.tos.trade_export import (
    DASHBOARD_SHEET_NAME,
    EXPECTED_HEADERS,
    TRADES_SHEET_NAME,
    _QTY_PRICE_DP,
    _PNL_COST_DP,
    export_trades,
    write_dashboard,
)
from domain.trading.journal.models import Trade


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_workbook_with_sheet(headers=None) -> Workbook:
    """Return a workbook with a trades_derived sheet and header row."""
    wb = Workbook()
    ws = wb.create_sheet(TRADES_SHEET_NAME)
    hdr = headers if headers is not None else EXPECTED_HEADERS
    for col, header in enumerate(hdr, start=1):
        ws.cell(row=1, column=col, value=header)
    return wb


def _make_trade(
    trade_id: str = "abc123",
    symbol: str = "TSLA",
    direction: str = "LONG",
    gross_pnl: str = "100.00",
    total_commission: str = "1.50",
    total_fees: str = "0.25",
) -> Trade:
    return Trade(
        trade_id=trade_id,
        symbol=symbol,
        direction=direction,
        open_timestamp=datetime(2026, 1, 1, 9, 0, 0),
        close_timestamp=datetime(2026, 1, 1, 9, 30, 0),
        total_quantity=Decimal("100"),
        avg_entry_price=Decimal("10.00"),
        avg_exit_price=Decimal("11.00"),
        gross_pnl=Decimal(gross_pnl),
        total_commission=Decimal(total_commission),
        total_fees=Decimal(total_fees),
        net_pnl=Decimal(gross_pnl) - Decimal(total_commission) - Decimal(total_fees),
        holding_minutes=30,
        max_abs_position=Decimal("100"),
        entry_fill_ids=["A"],
        exit_fill_ids=["B"],
    )


# ---------------------------------------------------------------------------
# Fail-closed: missing sheet
# ---------------------------------------------------------------------------


def test_fail_closed_missing_sheet():
    """ValueError is raised immediately when trades_derived is absent."""
    wb = Workbook()
    # Default sheet is "Sheet" — no trades_derived sheet
    with pytest.raises(ValueError, match=TRADES_SHEET_NAME):
        export_trades([_make_trade()], wb)


# ---------------------------------------------------------------------------
# Fail-closed: header mismatch
# ---------------------------------------------------------------------------


def test_fail_closed_header_mismatch_wrong_order():
    """ValueError on header mismatch — no data written."""
    wrong_headers = list(EXPECTED_HEADERS)
    wrong_headers[2], wrong_headers[3] = wrong_headers[3], wrong_headers[2]  # swap cols 3,4
    wb = _make_workbook_with_sheet(headers=wrong_headers)

    with pytest.raises(ValueError, match="header mismatch"):
        export_trades([_make_trade()], wb)

    # No data rows should have been written
    ws = wb[TRADES_SHEET_NAME]
    assert ws.max_row == 1


def test_fail_closed_header_mismatch_missing_side():
    """Old 12-column template (without side) is rejected."""
    old_headers = [h for h in EXPECTED_HEADERS if h != "side"]
    wb = _make_workbook_with_sheet(headers=old_headers)

    with pytest.raises(ValueError, match="header mismatch"):
        export_trades([_make_trade()], wb)


# ---------------------------------------------------------------------------
# Side column
# ---------------------------------------------------------------------------


def test_side_column_long():
    """direction='LONG' is written to the side column (col 3)."""
    wb = _make_workbook_with_sheet()
    export_trades([_make_trade(direction="LONG")], wb)

    ws = wb[TRADES_SHEET_NAME]
    assert ws.cell(row=2, column=3).value == "LONG"


def test_side_column_short():
    """direction='SHORT' is written to the side column (col 3)."""
    wb = _make_workbook_with_sheet()
    export_trades([_make_trade(direction="SHORT")], wb)

    ws = wb[TRADES_SHEET_NAME]
    assert ws.cell(row=2, column=3).value == "SHORT"


# ---------------------------------------------------------------------------
# Clear-and-rewrite
# ---------------------------------------------------------------------------


def test_clear_and_rewrite_single_run():
    """Trades are written correctly on a fresh sheet."""
    wb = _make_workbook_with_sheet()
    trade = _make_trade(trade_id="T1", symbol="TSLA")

    export_trades([trade], wb)

    ws = wb[TRADES_SHEET_NAME]
    assert ws.max_row == 2           # header + 1 data row
    assert ws.cell(row=2, column=1).value == "T1"
    assert ws.cell(row=2, column=2).value == "TSLA"


def test_clear_and_rewrite_second_run_replaces_first():
    """Second export overwrites previous trades; no stale rows remain."""
    wb = _make_workbook_with_sheet()

    trades_first = [_make_trade(trade_id="OLD1"), _make_trade(trade_id="OLD2")]
    export_trades(trades_first, wb)

    trades_second = [_make_trade(trade_id="NEW1")]
    export_trades(trades_second, wb)

    ws = wb[TRADES_SHEET_NAME]
    # Only 1 data row after second export
    assert ws.max_row == 2
    assert ws.cell(row=2, column=1).value == "NEW1"


def test_export_empty_trades_clears_sheet():
    """Exporting an empty list clears all data rows."""
    wb = _make_workbook_with_sheet()

    export_trades([_make_trade()], wb)
    assert wb[TRADES_SHEET_NAME].max_row == 2

    export_trades([], wb)
    assert wb[TRADES_SHEET_NAME].max_row == 1   # header only


# ---------------------------------------------------------------------------
# Decimal quantisation
# ---------------------------------------------------------------------------


def test_decimal_4dp_quantity():
    """total_quantity is written at 4dp, ROUND_HALF_UP (col 6)."""
    wb = _make_workbook_with_sheet()
    trade = _make_trade()
    trade.total_quantity = Decimal("12.34567")
    export_trades([trade], wb)

    value = wb[TRADES_SHEET_NAME].cell(row=2, column=6).value  # col 6 = total_quantity
    assert value == pytest.approx(float(Decimal("12.3457")))


def test_decimal_4dp_avg_entry_price():
    """avg_entry_price rounded to 4dp (col 7)."""
    wb = _make_workbook_with_sheet()
    trade = _make_trade()
    trade.avg_entry_price = Decimal("1.23456")
    export_trades([trade], wb)

    value = wb[TRADES_SHEET_NAME].cell(row=2, column=7).value  # col 7 = avg_entry_price
    assert value == pytest.approx(float(Decimal("1.2346")))


def test_decimal_2dp_gross_pnl():
    """gross_pnl rounded to 2dp, ROUND_HALF_UP (col 9)."""
    wb = _make_workbook_with_sheet()
    trade = _make_trade()
    trade.gross_pnl = Decimal("100.235")
    trade.net_pnl = Decimal("100.235")
    export_trades([trade], wb)

    value = wb[TRADES_SHEET_NAME].cell(row=2, column=9).value  # col 9 = gross_pnl
    assert value == pytest.approx(float(Decimal("100.24")))


def test_decimal_2dp_net_pnl():
    """net_pnl rounded to 2dp (col 12)."""
    wb = _make_workbook_with_sheet()
    trade = _make_trade()
    trade.net_pnl = Decimal("99.9950")
    export_trades([trade], wb)

    value = wb[TRADES_SHEET_NAME].cell(row=2, column=12).value  # col 12 = net_pnl
    assert value == pytest.approx(float(Decimal("100.00")))


# ---------------------------------------------------------------------------
# Header row preservation
# ---------------------------------------------------------------------------


def test_header_row_preserved_after_export():
    """Row 1 values are unchanged after clear-and-rewrite."""
    wb = _make_workbook_with_sheet()
    export_trades([_make_trade()], wb)

    # Run again to exercise the clear path
    export_trades([_make_trade(trade_id="T2")], wb)

    ws = wb[TRADES_SHEET_NAME]
    actual_headers = [ws.cell(row=1, column=c).value for c in range(1, len(EXPECTED_HEADERS) + 1)]
    assert actual_headers == EXPECTED_HEADERS


def test_header_row_preserved_when_empty_export():
    """Header row intact even after exporting zero trades."""
    wb = _make_workbook_with_sheet()
    export_trades([], wb)

    ws = wb[TRADES_SHEET_NAME]
    actual_headers = [ws.cell(row=1, column=c).value for c in range(1, len(EXPECTED_HEADERS) + 1)]
    assert actual_headers == EXPECTED_HEADERS


# ---------------------------------------------------------------------------
# Column order / holding_minutes
# ---------------------------------------------------------------------------


def test_column_order_and_holding_minutes():
    """All 14 columns are written in the correct order."""
    wb = _make_workbook_with_sheet()
    trade = _make_trade()
    export_trades([trade], wb)

    ws = wb[TRADES_SHEET_NAME]
    row = [ws.cell(row=2, column=c).value for c in range(1, 15)]

    assert row[0] == trade.trade_id          # col 1: trade_id
    assert row[1] == trade.symbol            # col 2: symbol
    assert row[2] == trade.direction         # col 3: side
    assert row[3] == trade.open_timestamp    # col 4: open_timestamp
    assert row[4] == trade.close_timestamp   # col 5: close_timestamp
    # cols 6-12: numeric (tested via quantisation tests)
    assert row[12] == trade.holding_minutes  # col 13: holding_minutes
    assert row[13] == 100.0                  # col 14: max_abs_position (100 → 4dp float)


# ---------------------------------------------------------------------------
# Export ordering: newest-first (descending close_timestamp)
# ---------------------------------------------------------------------------


def _make_trade_at(trade_id: str, close_hour: int, open_hour: int) -> Trade:
    """Helper: trade with specific open/close hours on 2026-01-01."""
    return Trade(
        trade_id=trade_id,
        symbol="TSLA",
        direction="LONG",
        open_timestamp=datetime(2026, 1, 1, open_hour, 0, 0),
        close_timestamp=datetime(2026, 1, 1, close_hour, 0, 0),
        total_quantity=Decimal("100"),
        avg_entry_price=Decimal("10"),
        avg_exit_price=Decimal("11"),
        gross_pnl=Decimal("100"),
        total_commission=Decimal("0"),
        total_fees=Decimal("0"),
        net_pnl=Decimal("100"),
        holding_minutes=(close_hour - open_hour) * 60,
        max_abs_position=Decimal("100"),
        entry_fill_ids=[trade_id + "_E"],
        exit_fill_ids=[trade_id + "_X"],
    )


def test_export_ordering_newest_first():
    """trades_derived rows are written newest-close-timestamp first.

    Input order is intentionally scrambled; the exported sheet must be
    sorted descending by close_timestamp regardless of insertion order.
    """
    wb = _make_workbook_with_sheet()

    # Three trades with close hours 10, 14, 12 — scrambled
    t_10am = _make_trade_at("TRADE_10", close_hour=10, open_hour=9)
    t_14pm = _make_trade_at("TRADE_14", close_hour=14, open_hour=13)
    t_12pm = _make_trade_at("TRADE_12", close_hour=12, open_hour=11)

    export_trades([t_10am, t_14pm, t_12pm], wb)  # scrambled input

    ws = wb[TRADES_SHEET_NAME]
    # Read back close_timestamps (col 5) for rows 2, 3, 4
    close_times = [ws.cell(row=r, column=5).value for r in range(2, 5)]

    assert close_times[0] == datetime(2026, 1, 1, 14, 0, 0), "Row 2 should be 14:00"
    assert close_times[1] == datetime(2026, 1, 1, 12, 0, 0), "Row 3 should be 12:00"
    assert close_times[2] == datetime(2026, 1, 1, 10, 0, 0), "Row 4 should be 10:00"


def test_export_ordering_tiebreak_open_timestamp():
    """When close_timestamp is identical, open_timestamp descending is the tiebreak."""
    wb = _make_workbook_with_sheet()

    # Both close at 14:00; earlier open (12:00) should come after later open (13:00)
    t_later_open  = _make_trade_at("T_LATER",  close_hour=14, open_hour=13)
    t_earlier_open = _make_trade_at("T_EARLIER", close_hour=14, open_hour=12)

    export_trades([t_earlier_open, t_later_open], wb)  # scrambled

    ws = wb[TRADES_SHEET_NAME]
    row2_id = ws.cell(row=2, column=1).value
    row3_id = ws.cell(row=3, column=1).value

    assert row2_id == "T_LATER",   "Later open should appear first (desc open_timestamp)"
    assert row3_id == "T_EARLIER"


def test_export_ordering_tiebreak_trade_id():
    """When both timestamps are identical, trade_id ascending is the final tiebreak."""
    wb = _make_workbook_with_sheet()

    t_b = _make_trade_at("BBB", close_hour=10, open_hour=9)
    t_a = _make_trade_at("AAA", close_hour=10, open_hour=9)
    t_c = _make_trade_at("CCC", close_hour=10, open_hour=9)

    export_trades([t_c, t_a, t_b], wb)  # scrambled

    ws = wb[TRADES_SHEET_NAME]
    ids = [ws.cell(row=r, column=1).value for r in range(2, 5)]

    assert ids == ["AAA", "BBB", "CCC"], f"Expected ascending trade_id, got {ids}"


def test_export_ordering_deterministic():
    """Same trades exported twice produce identical row order."""
    wb1 = _make_workbook_with_sheet()
    wb2 = _make_workbook_with_sheet()

    trades = [
        _make_trade_at("T3", close_hour=15, open_hour=14),
        _make_trade_at("T1", close_hour=9,  open_hour=8),
        _make_trade_at("T2", close_hour=11, open_hour=10),
    ]

    export_trades(trades, wb1)
    export_trades(trades, wb2)

    ws1 = wb1[TRADES_SHEET_NAME]
    ws2 = wb2[TRADES_SHEET_NAME]

    ids1 = [ws1.cell(row=r, column=1).value for r in range(2, 5)]
    ids2 = [ws2.cell(row=r, column=1).value for r in range(2, 5)]

    assert ids1 == ids2
    assert ids1 == ["T3", "T2", "T1"]  # descending close_timestamp


# ---------------------------------------------------------------------------
# Helpers for dashboard tests
# ---------------------------------------------------------------------------


def _make_workbook_with_dashboard() -> Workbook:
    """Return a workbook with both trades_derived and dashboard sheets."""
    wb = Workbook()
    ws_trades = wb.create_sheet(TRADES_SHEET_NAME)
    for col, header in enumerate(EXPECTED_HEADERS, start=1):
        ws_trades.cell(row=1, column=col, value=header)
    ws_dash = wb.create_sheet(DASHBOARD_SHEET_NAME)
    ws_dash.cell(row=1, column=1, value="SYSTEM DASHBOARD (AUTO-GENERATED)")
    return wb


def _make_trade_with_pnl(
    trade_id: str,
    net_pnl: str,
    close_year: int = 2026,
    close_month: int = 1,
) -> Trade:
    return Trade(
        trade_id=trade_id,
        symbol="TSLA",
        direction="LONG",
        open_timestamp=datetime(close_year, close_month, 1, 9, 0, 0),
        close_timestamp=datetime(close_year, close_month, 1, 9, 30, 0),
        total_quantity=Decimal("100"),
        avg_entry_price=Decimal("10.00"),
        avg_exit_price=Decimal("11.00"),
        gross_pnl=Decimal(net_pnl),
        total_commission=Decimal("0"),
        total_fees=Decimal("0"),
        net_pnl=Decimal(net_pnl),
        holding_minutes=30,
        max_abs_position=Decimal("100"),
        entry_fill_ids=[trade_id + "_E"],
        exit_fill_ids=[trade_id + "_X"],
    )


# ---------------------------------------------------------------------------
# write_dashboard: fail-closed
# ---------------------------------------------------------------------------


def test_write_dashboard_fail_closed_missing_sheet():
    """ValueError when dashboard sheet is absent."""
    wb = Workbook()
    with pytest.raises(ValueError, match=DASHBOARD_SHEET_NAME):
        write_dashboard([_make_trade()], wb)


# ---------------------------------------------------------------------------
# write_dashboard: summary metrics
# ---------------------------------------------------------------------------


def test_write_dashboard_total_trades():
    """Total Trades value matches number of trades provided."""
    wb = _make_workbook_with_dashboard()
    trades = [_make_trade_with_pnl("T1", "100"), _make_trade_with_pnl("T2", "-50")]
    write_dashboard(trades, wb)

    ws = wb[DASHBOARD_SHEET_NAME]
    labels = {ws.cell(row=r, column=1).value: ws.cell(row=r, column=2).value
              for r in range(1, ws.max_row + 1)}
    assert labels["Total Trades"] == 2


def test_write_dashboard_net_pnl_and_win_rate():
    """Net P/L and Win Rate are computed correctly."""
    wb = _make_workbook_with_dashboard()
    # 2 wins, 1 loss → win rate 66.7%; net = 100 + 50 - 30 = 120
    trades = [
        _make_trade_with_pnl("T1", "100"),
        _make_trade_with_pnl("T2", "50"),
        _make_trade_with_pnl("T3", "-30"),
    ]
    write_dashboard(trades, wb)

    ws = wb[DASHBOARD_SHEET_NAME]
    labels = {ws.cell(row=r, column=1).value: ws.cell(row=r, column=2).value
              for r in range(1, ws.max_row + 1)}
    assert labels["Net P/L"] == pytest.approx(120.0)
    assert labels["Win Rate"] == "66.7%"
    assert labels["All-Time P/L"] == pytest.approx(120.0)


def test_write_dashboard_r_multiple_placeholder():
    """Average R Multiple is a placeholder string (no trades_review data)."""
    wb = _make_workbook_with_dashboard()
    write_dashboard([_make_trade_with_pnl("T1", "100")], wb)

    ws = wb[DASHBOARD_SHEET_NAME]
    labels = {ws.cell(row=r, column=1).value: ws.cell(row=r, column=2).value
              for r in range(1, ws.max_row + 1)}
    assert "pending trades_review" in str(labels.get("Average R Multiple", ""))


def test_write_dashboard_latest_day_pnl():
    """Latest Day P/L shows P/L for the most recent trading day."""
    wb = _make_workbook_with_dashboard()
    trades = [
        _make_trade_with_pnl("T1", "100", close_year=2026, close_month=1),
        _make_trade_with_pnl("T2", "50",  close_year=2026, close_month=2),
        _make_trade_with_pnl("T3", "-30", close_year=2026, close_month=2),
    ]
    write_dashboard(trades, wb)

    ws = wb[DASHBOARD_SHEET_NAME]
    labels = {ws.cell(row=r, column=1).value: ws.cell(row=r, column=2).value
              for r in range(1, ws.max_row + 1)}
    # Latest day is 2026-02-01; P/L = 50 + (-30) = 20, trade count = 2
    assert any("Latest Day P/L" in str(k) for k in labels.keys())
    latest_key = next(k for k in labels.keys() if k and "Latest Day P/L" in k)
    assert labels[latest_key] == pytest.approx(20.0)
    assert "2026-02-01" in latest_key
    count_key = next(k for k in labels.keys() if k and "Latest Day Trades" in k)
    assert labels[count_key] == 2
    assert "2026-02-01" in count_key


def test_write_dashboard_monthly_pnl():
    """Monthly P/L rows are written, one per calendar month."""
    wb = _make_workbook_with_dashboard()
    trades = [
        _make_trade_with_pnl("T1", "100", close_year=2026, close_month=1),
        _make_trade_with_pnl("T2", "50",  close_year=2026, close_month=1),
        _make_trade_with_pnl("T3", "-20", close_year=2026, close_month=2),
    ]
    write_dashboard(trades, wb)

    ws = wb[DASHBOARD_SHEET_NAME]
    # Scan only the "Monthly P/L" section (stops at the next blank row)
    in_section = False
    monthly = {}
    for r in range(1, ws.max_row + 1):
        label = ws.cell(row=r, column=1).value
        value = ws.cell(row=r, column=2).value
        if label == "Monthly P/L":
            in_section = True
            continue
        if in_section:
            if label is None:
                break
            monthly[label] = value
    assert monthly.get("2026-01") == pytest.approx(150.0)
    assert monthly.get("2026-02") == pytest.approx(-20.0)


def test_write_dashboard_yearly_pnl():
    """Yearly P/L rows are written, one per calendar year."""
    wb = _make_workbook_with_dashboard()
    trades = [
        _make_trade_with_pnl("T1", "200", close_year=2025, close_month=12),
        _make_trade_with_pnl("T2", "100", close_year=2026, close_month=1),
    ]
    write_dashboard(trades, wb)

    ws = wb[DASHBOARD_SHEET_NAME]
    labels = {ws.cell(row=r, column=1).value: ws.cell(row=r, column=2).value
              for r in range(1, ws.max_row + 1)}
    assert labels.get("2025") == pytest.approx(200.0)
    assert labels.get("2026") == pytest.approx(100.0)


# ---------------------------------------------------------------------------
# write_dashboard: idempotent
# ---------------------------------------------------------------------------


def test_write_dashboard_idempotent():
    """Running write_dashboard twice produces the same output."""
    wb = _make_workbook_with_dashboard()
    trades = [_make_trade_with_pnl("T1", "100"), _make_trade_with_pnl("T2", "-50")]

    write_dashboard(trades, wb)
    ws = wb[DASHBOARD_SHEET_NAME]
    rows_first = [(ws.cell(row=r, column=1).value, ws.cell(row=r, column=2).value)
                  for r in range(1, ws.max_row + 1)]

    write_dashboard(trades, wb)
    rows_second = [(ws.cell(row=r, column=1).value, ws.cell(row=r, column=2).value)
                   for r in range(1, ws.max_row + 1)]

    assert rows_first == rows_second


# ---------------------------------------------------------------------------
# write_dashboard: title row preserved; other sheets untouched
# ---------------------------------------------------------------------------


def test_write_dashboard_title_row_preserved():
    """Row 1 title is never modified by write_dashboard."""
    wb = _make_workbook_with_dashboard()
    write_dashboard([_make_trade_with_pnl("T1", "50")], wb)

    ws = wb[DASHBOARD_SHEET_NAME]
    assert ws.cell(row=1, column=1).value == "SYSTEM DASHBOARD (AUTO-GENERATED)"


def test_write_dashboard_does_not_mutate_trades_derived():
    """write_dashboard does not alter the trades_derived sheet."""
    wb = _make_workbook_with_dashboard()
    export_trades([_make_trade()], wb)
    row_count_before = wb[TRADES_SHEET_NAME].max_row

    write_dashboard([_make_trade_with_pnl("T1", "100")], wb)

    assert wb[TRADES_SHEET_NAME].max_row == row_count_before


# ---------------------------------------------------------------------------
# write_dashboard: empty trades edge case
# ---------------------------------------------------------------------------


def test_write_dashboard_empty_trades():
    """write_dashboard with no trades writes zeros without crashing."""
    wb = _make_workbook_with_dashboard()
    write_dashboard([], wb)

    ws = wb[DASHBOARD_SHEET_NAME]
    labels = {ws.cell(row=r, column=1).value: ws.cell(row=r, column=2).value
              for r in range(1, ws.max_row + 1)}
    assert labels["Total Trades"] == 0
    assert labels["Net P/L"] == pytest.approx(0.0)
    assert labels["Win Rate"] == "0.0%"


# ---------------------------------------------------------------------------
# write_dashboard: biggest loss days and monthly P/L excl. loss days
# ---------------------------------------------------------------------------


def test_write_dashboard_biggest_loss_days_listed_worst_first():
    """Biggest loss days section shows worst days first; only negative-P/L days included."""
    wb = _make_workbook_with_dashboard()
    trades = [
        _make_trade_with_pnl("T1", "-500", close_year=2026, close_month=1),
        _make_trade_with_pnl("T2", "-100", close_year=2026, close_month=2),
        _make_trade_with_pnl("T3", "200",  close_year=2026, close_month=3),
    ]
    write_dashboard(trades, wb)

    ws = wb[DASHBOARD_SHEET_NAME]
    # Scan for the "Biggest Loss Days" section and collect its date-rows
    in_loss_section = False
    loss_section_rows = {}
    for r in range(1, ws.max_row + 1):
        label = ws.cell(row=r, column=1).value
        value = ws.cell(row=r, column=2).value
        if label and "Biggest Loss Days" in str(label):
            in_loss_section = True
            continue
        if in_loss_section:
            if label is None:
                break
            loss_section_rows[label] = value
    # Loss days appear with correct negative values
    assert loss_section_rows.get("2026-01-01") == pytest.approx(-500.0)
    assert loss_section_rows.get("2026-02-01") == pytest.approx(-100.0)
    # Profitable day must NOT be in the loss section
    assert "2026-03-01" not in loss_section_rows


def test_write_dashboard_monthly_excl_biggest_loss_days():
    """Monthly P/L (excl. loss days) recalculates without the worst N days."""
    wb = _make_workbook_with_dashboard()
    # January: day 1 = -500 (worst globally), day 2 = +200; net = -300
    # Excl. top-5 loss days removes 2026-01-01 → Jan adjusted = +200
    from datetime import datetime as dt
    from decimal import Decimal as D

    def _t(tid, pnl, day):
        return Trade(
            trade_id=tid, symbol="TSLA", direction="LONG",
            open_timestamp=dt(2026, 1, day, 9, 0),
            close_timestamp=dt(2026, 1, day, 9, 30),
            total_quantity=D("100"), avg_entry_price=D("10"), avg_exit_price=D("10"),
            gross_pnl=D(pnl), total_commission=D("0"), total_fees=D("0"),
            net_pnl=D(pnl), holding_minutes=30, max_abs_position=D("100"),
            entry_fill_ids=[tid + "E"], exit_fill_ids=[tid + "X"],
        )

    write_dashboard([_t("T1", "-500", 1), _t("T2", "200", 2)], wb)

    ws = wb[DASHBOARD_SHEET_NAME]
    in_excl_section = False
    excl_monthly = {}
    for r in range(1, ws.max_row + 1):
        label = ws.cell(row=r, column=1).value
        value = ws.cell(row=r, column=2).value
        if label and str(label).startswith("Monthly P/L (excl."):
            in_excl_section = True
            continue
        if in_excl_section:
            if label is None:
                break
            excl_monthly[label] = value
    # Day 1 (-500) is excluded; only day 2 (+200) counts
    assert excl_monthly.get("2026-01") == pytest.approx(200.0)


# ---------------------------------------------------------------------------
# write_dashboard: biggest gain days
# ---------------------------------------------------------------------------


def test_write_dashboard_biggest_gain_days_present():
    """Biggest Gain Days section shows top profitable days best-first."""
    wb = _make_workbook_with_dashboard()
    trades = [
        _make_trade_with_pnl("T1", "500",  close_year=2026, close_month=1),
        _make_trade_with_pnl("T2", "200",  close_year=2026, close_month=2),
        _make_trade_with_pnl("T3", "-100", close_year=2026, close_month=3),
    ]
    write_dashboard(trades, wb)

    ws = wb[DASHBOARD_SHEET_NAME]
    labels = {ws.cell(row=r, column=1).value: ws.cell(row=r, column=2).value
              for r in range(1, ws.max_row + 1)}
    # Best gain day appears
    assert labels.get("2026-01-01") == pytest.approx(500.0)
    assert labels.get("2026-02-01") == pytest.approx(200.0)


# ---------------------------------------------------------------------------
# write_dashboard: first 5 min vs rest of day
# ---------------------------------------------------------------------------


def _make_trade_at_time(tid, pnl, hour, minute):
    """Trade opened at specific hour:minute on 2026-01-01."""
    from datetime import datetime as dt
    from decimal import Decimal as D
    return Trade(
        trade_id=tid, symbol="TSLA", direction="LONG",
        open_timestamp=dt(2026, 1, 1, hour, minute, 0),
        close_timestamp=dt(2026, 1, 1, hour, minute + 5, 0),
        total_quantity=D("100"), avg_entry_price=D("10"), avg_exit_price=D("10"),
        gross_pnl=D(pnl), total_commission=D("0"), total_fees=D("0"),
        net_pnl=D(pnl), holding_minutes=5, max_abs_position=D("100"),
        entry_fill_ids=[tid + "E"], exit_fill_ids=[tid + "X"],
    )


def test_write_dashboard_first5min_vs_rest_of_day():
    """First 5 min section shows correct trade counts and P/L split."""
    wb = _make_workbook_with_dashboard()
    # First 5 min: 06:30 (-100), 06:32 (+50); Rest: 07:00 (+300)
    trades = [
        _make_trade_at_time("T1", "-100", hour=6, minute=30),
        _make_trade_at_time("T2", "50",   hour=6, minute=32),
        _make_trade_at_time("T3", "300",  hour=7, minute=0),
    ]
    write_dashboard(trades, wb)

    ws = wb[DASHBOARD_SHEET_NAME]
    labels = {ws.cell(row=r, column=1).value: ws.cell(row=r, column=2).value
              for r in range(1, ws.max_row + 1)}

    assert labels.get("  First 5 min — Trades") == 2
    assert labels.get("  First 5 min — Total P/L") == pytest.approx(-50.0)
    assert labels.get("  First 5 min — Win Rate") == "50.0%"
    assert labels.get("  Rest of day — Trades") == 1
    assert labels.get("  Rest of day — Total P/L") == pytest.approx(300.0)
    assert labels.get("  Rest of day — Win Rate") == "100.0%"


# ---------------------------------------------------------------------------
# write_dashboard: monthly P/L with loss days capped at -$250
# ---------------------------------------------------------------------------


def test_write_dashboard_monthly_capped_loss_days():
    """Monthly P/L (capped) replaces each top-N loss day with -$250."""
    wb = _make_workbook_with_dashboard()
    # January: day 1 = -500 (worst globally), day 2 = +200; net = -300
    # Capped: excl(-500) +200 = +200, then add -250 cap → +200 - 250 = -50
    from datetime import datetime as dt
    from decimal import Decimal as D

    def _t(tid, pnl, day):
        return Trade(
            trade_id=tid, symbol="TSLA", direction="LONG",
            open_timestamp=dt(2026, 1, day, 9, 0),
            close_timestamp=dt(2026, 1, day, 9, 30),
            total_quantity=D("100"), avg_entry_price=D("10"), avg_exit_price=D("10"),
            gross_pnl=D(pnl), total_commission=D("0"), total_fees=D("0"),
            net_pnl=D(pnl), holding_minutes=30, max_abs_position=D("100"),
            entry_fill_ids=[tid + "E"], exit_fill_ids=[tid + "X"],
        )

    write_dashboard([_t("T1", "-500", 1), _t("T2", "200", 2)], wb)

    ws = wb[DASHBOARD_SHEET_NAME]
    in_capped_section = False
    capped_monthly = {}
    for r in range(1, ws.max_row + 1):
        label = ws.cell(row=r, column=1).value
        value = ws.cell(row=r, column=2).value
        if label and "capped at -$250" in str(label):
            in_capped_section = True
            continue
        if in_capped_section:
            if label is None:
                break
            capped_monthly[label] = value
    # Day 1 actual loss (-500) replaced with cap (-250); day 2 (+200) kept: net = -50
    assert capped_monthly.get("2026-01") == pytest.approx(-50.0)
