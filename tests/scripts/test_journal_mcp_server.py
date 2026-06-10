"""Unit tests for scripts/journal_mcp_server.py."""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core_os.db.engine import Base
from core_os.db.models import IntradayFill, Bar, TradeRecord, FillRecord
from scripts.journal_mcp_server import (
    _compute_intraday_pnl,
    _get_bars,
    _get_edge,
    _get_fills_db,
    _get_intraday_fills,
    _get_performance_summary,
    _get_summary_data,
    _get_trades,
    _get_today_summary,
    _kill_switch_error,
    _utc_to_pacific,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def in_memory_session(monkeypatch):
    engine = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr("scripts.journal_mcp_server.SessionLocal", Session)
    session = Session()
    yield session
    session.close()
    Base.metadata.drop_all(engine)


def _make_trade_row(session, *, trade_id=None, date="2026-04-28", symbol="TSLA",
                    direction="LONG", net_pnl=250.0, gross_pnl=251.0,
                    open_hour=13, open_minute=30, close_hour=14, close_minute=0):
    """Insert a TradeRecord into the in-memory session."""
    import json as _json
    tid = trade_id or ("tr" + "a" * 62)
    row = TradeRecord(
        trade_id=tid,
        date=date,
        symbol=symbol,
        direction=direction,
        open_timestamp=datetime(int(date[:4]), int(date[5:7]), int(date[8:10]),
                                open_hour, open_minute),
        close_timestamp=datetime(int(date[:4]), int(date[5:7]), int(date[8:10]),
                                 close_hour, close_minute),
        total_quantity=100.0,
        avg_entry_price=250.0,
        avg_exit_price=255.0,
        gross_pnl=gross_pnl,
        total_commission=0.65,
        total_fees=0.35,
        net_pnl=net_pnl,
        holding_minutes=30,
        max_abs_position=100.0,
        entry_fill_ids=_json.dumps([]),
        exit_fill_ids=_json.dumps([]),
        auction_state="regular",
        setup_tag="vwap",
        trade_allowed="Y",
        location_tag="at_vwap",
        market_state="trend",
        acceptance_type="full",
        setup_quality=3,
        vwap_condition="above",
        entry_type="limit",
        decision_quality="A",
    )
    session.add(row)
    session.commit()
    return row


def _make_fill_row(session, *, date="2026-04-28", ext_id="schwab_1", symbol="TSLA",
                   side="BUY", qty=100, price=374.54):
    ts = datetime(2026, 4, 28, 14, 30, tzinfo=timezone.utc)
    fill = IntradayFill(
        date=date,
        external_trade_id=ext_id,
        timestamp=ts,
        symbol=symbol,
        side=side,
        quantity=qty,
        price=price,
        account="TOS_PRIMARY",
        fetched_at=datetime.now(timezone.utc),
    )
    session.add(fill)
    session.commit()
    return fill


def _make_bar_row(session, *, symbol="TSLA", date="2026-04-28", hour=6, minute=30):
    ts = datetime(2026, 4, 28, hour, minute)  # naive Pacific, matching real bar storage
    bar = Bar(
        symbol=symbol,
        date=date,
        timestamp=ts,
        open=370.0,
        high=375.0,
        low=369.0,
        close=373.0,
        volume=50000,
    )
    session.add(bar)
    session.commit()
    return bar


# ---------------------------------------------------------------------------
# TestGetIntradayFills
# ---------------------------------------------------------------------------

class TestGetIntradayFills:
    def test_returns_fills_for_date(self, in_memory_session):
        _make_fill_row(in_memory_session, date="2026-04-28")
        result = _get_intraday_fills("2026-04-28")
        assert len(result) == 1
        assert result[0]["symbol"] == "TSLA"
        assert result[0]["side"] == "BUY"
        assert result[0]["quantity"] == 100

    def test_timestamps_converted_to_pacific(self, in_memory_session):
        _make_fill_row(in_memory_session, date="2026-04-28")
        result = _get_intraday_fills("2026-04-28")
        ts = result[0]["timestamp"]
        expected_ts = _utc_to_pacific(
            datetime(2026, 4, 28, 14, 30, tzinfo=timezone.utc)
        )
        assert ts == expected_ts

    def test_empty_for_date_with_no_fills(self, in_memory_session):
        result = _get_intraday_fills("2025-01-01")
        assert result == []

    def test_today_alias_resolves(self, in_memory_session):
        from datetime import date
        today = date.today().isoformat()
        _make_fill_row(in_memory_session, date=today)
        result = _get_intraday_fills("today")
        assert len(result) == 1


# ---------------------------------------------------------------------------
# TestGetTrades
# ---------------------------------------------------------------------------

class TestGetTrades:
    def test_filters_by_date_range(self, in_memory_session):
        _make_trade_row(in_memory_session, trade_id="tr" + "a" * 62, date="2026-04-01",
                        symbol="TSLA", direction="LONG", net_pnl=250.0)
        _make_trade_row(in_memory_session, trade_id="tr" + "b" * 62, date="2026-03-01",
                        symbol="NVDA", direction="SHORT", net_pnl=-100.0)
        result = _get_trades("2026-04-01", "2026-04-30")
        assert len(result) == 1
        assert result[0]["symbol"] == "TSLA"

    def test_returns_expected_columns(self, in_memory_session):
        _make_trade_row(in_memory_session, trade_id="tr" + "c" * 62, date="2026-04-28",
                        symbol="TSLA", direction="LONG", net_pnl=250.0)
        result = _get_trades("2026-04-28", "2026-04-28")
        assert len(result) == 1
        assert "symbol" in result[0]
        assert "net_pnl" in result[0]
        assert "decision_quality" in result[0]

    def test_returns_empty_for_out_of_range(self, in_memory_session):
        _make_trade_row(in_memory_session, trade_id="tr" + "d" * 62, date="2026-04-28",
                        symbol="TSLA", direction="LONG", net_pnl=250.0)
        result = _get_trades("2020-01-01", "2020-01-31")
        assert result == []


# ---------------------------------------------------------------------------
# TestGetEdge
# ---------------------------------------------------------------------------

class TestGetEdge:
    def _edge_table(self):
        return [
            {"location_tag": "vwap", "direction": "LONG", "expectancy": 0.35,
             "win_rate": 0.62, "n": 48, "edge_signal": "POSITIVE_EDGE"},
            {"location_tag": "vwap", "direction": "SHORT", "expectancy": 0.10,
             "win_rate": 0.50, "n": 20, "edge_signal": "UNCERTAIN"},
            {"location_tag": "mid_range", "direction": "LONG", "expectancy": -0.15,
             "win_rate": 0.38, "n": 30, "edge_signal": "NEGATIVE_EDGE"},
        ]

    def test_filters_by_single_tag(self, tmp_path):
        edge_file = tmp_path / "edge_table.json"
        edge_file.write_text(json.dumps(self._edge_table()))
        with mock.patch("scripts.journal_mcp_server._EDGE_TABLE_PATH", edge_file):
            result = _get_edge({"location_tag": "vwap"})
        assert len(result) == 2
        assert all(r["location_tag"] == "vwap" for r in result)

    def test_filters_by_multiple_tags(self, tmp_path):
        edge_file = tmp_path / "edge_table.json"
        edge_file.write_text(json.dumps(self._edge_table()))
        with mock.patch("scripts.journal_mcp_server._EDGE_TABLE_PATH", edge_file):
            result = _get_edge({"location_tag": "vwap", "direction": "LONG"})
        assert len(result) == 1
        assert result[0]["expectancy"] == 0.35
        assert result[0]["win_rate"] == 0.62

    def test_returns_empty_if_no_match(self, tmp_path):
        edge_file = tmp_path / "edge_table.json"
        edge_file.write_text(json.dumps(self._edge_table()))
        with mock.patch("scripts.journal_mcp_server._EDGE_TABLE_PATH", edge_file):
            result = _get_edge({"location_tag": "nonexistent"})
        assert result == []

    def test_returns_empty_if_file_missing(self, tmp_path):
        missing = tmp_path / "no_edge.json"
        with mock.patch("scripts.journal_mcp_server._EDGE_TABLE_PATH", missing):
            result = _get_edge({"location_tag": "vwap"})
        assert result == []


# ---------------------------------------------------------------------------
# TestGetPerformanceSummary
# ---------------------------------------------------------------------------

class TestGetPerformanceSummary:
    def _insert_trades(self, session):
        _make_trade_row(session, trade_id="tr" + "p" * 62, date="2026-04-28",
                        symbol="TSLA", direction="LONG", net_pnl=300.0,
                        open_hour=14, close_hour=15)
        _make_trade_row(session, trade_id="tr" + "q" * 62, date="2026-04-27",
                        symbol="TSLA", direction="LONG", net_pnl=-150.0,
                        open_hour=14, close_hour=14, close_minute=30)

    def test_computes_correct_totals(self, in_memory_session):
        self._insert_trades(in_memory_session)
        result = _get_performance_summary("2026-04-27", "2026-04-28")
        assert result["trade_count"] == 2
        assert result["total_pnl"] == pytest.approx(150.0, abs=0.01)
        assert result["win_rate"] == 0.5

    def test_computes_correct_winner_loser(self, in_memory_session):
        self._insert_trades(in_memory_session)
        result = _get_performance_summary("2026-04-27", "2026-04-28")
        assert result["avg_winner"] == pytest.approx(300.0, abs=0.01)
        assert result["avg_loser"] == pytest.approx(-150.0, abs=0.01)

    def test_best_worst_day(self, in_memory_session):
        self._insert_trades(in_memory_session)
        result = _get_performance_summary("2026-04-27", "2026-04-28")
        best_date, best_pnl = result["best_day"]
        worst_date, worst_pnl = result["worst_day"]
        assert best_pnl > worst_pnl

    def test_empty_returns_zero_trade_count(self, in_memory_session):
        result = _get_performance_summary("2020-01-01", "2020-01-02")
        assert result["trade_count"] == 0


# ---------------------------------------------------------------------------
# TestGetBars
# ---------------------------------------------------------------------------

class TestGetBars:
    def test_returns_bars_for_symbol_and_date(self, in_memory_session):
        _make_bar_row(in_memory_session, symbol="TSLA", date="2026-04-28", hour=6, minute=30)
        result = _get_bars("TSLA", "2026-04-28", None, None)
        assert len(result) == 1
        assert result[0]["open"] == 370.0
        assert result[0]["close"] == 373.0
        assert result[0]["volume"] == 50000

    def test_timestamps_are_pacific(self, in_memory_session):
        _make_bar_row(in_memory_session, symbol="TSLA", date="2026-04-28", hour=6, minute=30)
        result = _get_bars("TSLA", "2026-04-28", None, None)
        ts = result[0]["timestamp"]
        # Stored as naive Pacific (UTC+7 offset subtracted at write time).
        # The stored value is 6:30 AM Pacific; isoformat should reflect a Pacific offset.
        assert "-07:00" in ts or "-08:00" in ts

    def test_start_time_filter_excludes_early_bars(self, in_memory_session):
        _make_bar_row(in_memory_session, symbol="TSLA", date="2026-04-28", hour=6, minute=30)
        _make_bar_row(in_memory_session, symbol="TSLA", date="2026-04-28", hour=7, minute=0)
        result = _get_bars("TSLA", "2026-04-28", "07:00", None)
        assert len(result) == 1
        assert "07:00" in result[0]["timestamp"]

    def test_end_time_filter_excludes_late_bars(self, in_memory_session):
        _make_bar_row(in_memory_session, symbol="TSLA", date="2026-04-28", hour=6, minute=30)
        _make_bar_row(in_memory_session, symbol="TSLA", date="2026-04-28", hour=7, minute=0)
        result = _get_bars("TSLA", "2026-04-28", None, "06:59")
        assert len(result) == 1
        assert "06:30" in result[0]["timestamp"]

    def test_empty_for_symbol_not_in_db(self, in_memory_session):
        result = _get_bars("NVDA", "2026-04-28", None, None)
        assert result == []

    def test_symbol_uppercased(self, in_memory_session):
        _make_bar_row(in_memory_session, symbol="TSLA", date="2026-04-28")
        result = _get_bars("tsla", "2026-04-28", None, None)
        assert len(result) == 1


# ---------------------------------------------------------------------------
# TestGetTodaySummary
# ---------------------------------------------------------------------------

class TestGetTodaySummary:
    def test_returns_fill_count_and_symbols(self, in_memory_session):
        from datetime import date
        today = date.today().isoformat()
        _make_fill_row(in_memory_session, date=today, ext_id="schwab_1", symbol="TSLA", side="BUY", qty=100)
        _make_fill_row(in_memory_session, date=today, ext_id="schwab_2", symbol="NVDA", side="SELL", qty=50)
        # _get_today_summary calls _get_trades (SQLite) — no trades in DB yet, returns []
        result = _get_today_summary()
        assert result["fill_count"] == 2
        assert "TSLA" in result["symbols_traded"]
        assert "NVDA" in result["symbols_traded"]
        assert result["total_buy_qty"] == 100
        assert result["total_sell_qty"] == 50

    def test_graceful_when_no_trades(self, in_memory_session):
        from datetime import date
        today = date.today().isoformat()
        _make_fill_row(in_memory_session, date=today, ext_id="schwab_1", symbol="TSLA")
        result = _get_today_summary()
        assert result["fill_count"] == 1
        assert result["estimated_trade_count"] == 0

    def test_empty_when_no_fills(self, in_memory_session):
        result = _get_today_summary()
        assert result["fill_count"] == 0
        assert result["symbols_traded"] == []
        assert result["time_range"]["first"] is None


# ---------------------------------------------------------------------------
# TestGetIntradayPnl
# ---------------------------------------------------------------------------

class TestGetIntradayPnl:
    def _add_fill(self, session, ext_id, side, qty, price, date=None):
        from datetime import date as date_cls
        today = date or date_cls.today().isoformat()
        ts = datetime(2026, 4, 29, 14, 30, tzinfo=timezone.utc)
        fill = IntradayFill(
            date=today,
            external_trade_id=ext_id,
            timestamp=ts,
            symbol="TSLA",
            side=side,
            quantity=qty,
            price=price,
            account="TOS_PRIMARY",
            fetched_at=datetime.now(timezone.utc),
        )
        session.add(fill)
        session.commit()

    def test_fifo_matches_buy_sell_correctly(self, in_memory_session):
        from datetime import date
        today = date.today().isoformat()
        self._add_fill(in_memory_session, "b1", "BUY",  100, 370.00, today)
        self._add_fill(in_memory_session, "s1", "SELL", 100, 371.00, today)
        result = _compute_intraday_pnl("today")
        assert result["trade_count"] == 1
        assert result["realized_pnl"] == 100.00
        assert result["win_count"] == 1
        assert result["loss_count"] == 0
        assert result["open_positions"] == []

    def test_short_trade_pnl_sign(self, in_memory_session):
        from datetime import date
        today = date.today().isoformat()
        self._add_fill(in_memory_session, "s1", "SELL", 100, 372.00, today)
        self._add_fill(in_memory_session, "b1", "BUY",  100, 370.00, today)
        result = _compute_intraday_pnl("today")
        # FIFO matches the BUY (370) against the SELL (372): P&L = (372-370)*100 = +200
        assert result["trade_count"] == 1
        assert result["realized_pnl"] == 200.00
        assert result["win_count"] == 1
        assert result["loss_count"] == 0
        assert result["open_positions"] == []

    def test_open_position_when_unmatched_buy(self, in_memory_session):
        from datetime import date
        today = date.today().isoformat()
        self._add_fill(in_memory_session, "b1", "BUY", 200, 371.00, today)
        self._add_fill(in_memory_session, "s1", "SELL", 100, 372.00, today)
        result = _compute_intraday_pnl("today")
        assert result["trade_count"] == 1
        assert len(result["open_positions"]) == 1
        assert result["open_positions"][0]["side"] == "LONG"
        assert result["open_positions"][0]["quantity"] == 100

    def test_flat_position_when_balanced(self, in_memory_session):
        from datetime import date
        today = date.today().isoformat()
        self._add_fill(in_memory_session, "b1", "BUY",  100, 370.00, today)
        self._add_fill(in_memory_session, "s1", "SELL", 100, 371.00, today)
        result = _compute_intraday_pnl("today")
        assert result["open_positions"] == []

    def test_empty_fills_returns_zeros(self, in_memory_session):
        result = _compute_intraday_pnl("today")
        assert result["realized_pnl"] == 0
        assert result["trade_count"] == 0
        assert result["fill_count"] == 0
        assert result["open_positions"] == []

    def test_kill_switch_blocks_tool(self):
        import asyncio
        from scripts.journal_mcp_server import call_tool
        with mock.patch("scripts.journal_mcp_server.is_kill_switch_active", return_value=True):
            result = asyncio.run(call_tool("get_intraday_pnl", {}))
        assert "kill switch" in result[0].text.lower()


# ---------------------------------------------------------------------------
# TestKillSwitch
# ---------------------------------------------------------------------------

class TestKillSwitch:
    def test_kill_switch_returns_error_text(self):
        result = _kill_switch_error()
        assert len(result) == 1
        assert "kill switch" in result[0].text.lower()

    def test_call_tool_blocked_when_kill_switch_active(self):
        import asyncio
        from scripts.journal_mcp_server import call_tool
        with mock.patch("scripts.journal_mcp_server.is_kill_switch_active", return_value=True):
            result = asyncio.run(call_tool("get_intraday_fills", {"date": "today"}))
        assert "kill switch" in result[0].text.lower()


# ---------------------------------------------------------------------------
# TestGetFillsDb (A11 — new tool)
# ---------------------------------------------------------------------------

def _make_fill_record_row(session, *, fill_id=None, date="2026-04-28", symbol="TSLA",
                          side="BUY", quantity=100.0, price=250.0, raw_spread="STOCK"):
    """Insert a FillRecord into the in-memory session."""
    fid = fill_id or ("f" + "a" * 63)
    row = FillRecord(
        fill_id=fid,
        date=date,
        timestamp=datetime(int(date[:4]), int(date[5:7]), int(date[8:10]),
                           14, 30, tzinfo=timezone.utc),
        symbol=symbol,
        side=side,
        quantity=quantity,
        price=price,
        raw_spread=raw_spread,
    )
    session.add(row)
    session.commit()
    return row


class TestGetFillsDb:
    def test_returns_fills_for_date(self, in_memory_session):
        _make_fill_record_row(in_memory_session, fill_id="f" + "a" * 63, date="2026-04-28")
        result = _get_fills_db("2026-04-28")
        assert len(result) == 1
        assert result[0]["symbol"] == "TSLA"
        assert result[0]["side"] == "BUY"

    def test_filters_by_stock_only(self, in_memory_session):
        _make_fill_record_row(in_memory_session, fill_id="f" + "a" * 63,
                              date="2026-04-28", raw_spread="STOCK")
        _make_fill_record_row(in_memory_session, fill_id="f" + "b" * 63,
                              date="2026-04-28", raw_spread="SINGLE")
        result = _get_fills_db("2026-04-28", stock_only=True)
        assert len(result) == 1
        assert result[0]["raw_spread"] == "STOCK"

    def test_no_filter_returns_all_spreads(self, in_memory_session):
        _make_fill_record_row(in_memory_session, fill_id="f" + "a" * 63,
                              date="2026-04-28", raw_spread="STOCK")
        _make_fill_record_row(in_memory_session, fill_id="f" + "b" * 63,
                              date="2026-04-28", raw_spread="SINGLE")
        result = _get_fills_db("2026-04-28", stock_only=False)
        assert len(result) == 2

    def test_empty_for_unknown_date(self, in_memory_session):
        result = _get_fills_db("2020-01-01")
        assert result == []

    def test_today_alias_resolves(self, in_memory_session):
        from datetime import date
        today = date.today().isoformat()
        _make_fill_record_row(in_memory_session, fill_id="f" + "c" * 63, date=today)
        result = _get_fills_db("today")
        assert len(result) == 1


# ---------------------------------------------------------------------------
# TestGetSummaryData (A11 — new tool)
# ---------------------------------------------------------------------------

class TestGetSummaryData:
    def test_returns_summary_keys(self, in_memory_session):
        _make_trade_row(in_memory_session, trade_id="tr" + "z" * 62, date="2026-04-28",
                        symbol="TSLA", direction="LONG", net_pnl=200.0)
        result = _get_summary_data()
        assert "total_trades" in result
        assert "total_net_pnl" in result
        assert "win_rate" in result
        assert "monthly_pnl" in result
        assert "first_5_min" in result

    def test_empty_db_returns_zero_trades(self, in_memory_session):
        result = _get_summary_data()
        assert result["total_trades"] == 0
        assert result["total_net_pnl"] == 0.0
