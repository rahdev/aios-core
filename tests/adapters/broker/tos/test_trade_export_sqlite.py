"""Tests for export_trades_to_db() — manual field preservation across re-derivation."""
import json
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core_os.db.engine import Base
from core_os.db.models import TradeRecord
from domain.trading.journal.models import Trade
from adapters.broker.tos.trade_export import _compute_summary, export_trades_to_db


@pytest.fixture
def mem_engine():
    """In-memory SQLite engine."""
    eng = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(eng)
    return eng


@pytest.fixture
def mem_session(mem_engine):
    Session = sessionmaker(bind=mem_engine)
    session = Session()
    yield session
    session.close()


def _make_trade(trade_id: str = "tr" + "a" * 62, **overrides) -> Trade:
    defaults = dict(
        trade_id=trade_id,
        symbol="TSLA",
        direction="LONG",
        open_timestamp=datetime(2026, 4, 28, 13, 30),
        close_timestamp=datetime(2026, 4, 28, 14, 0),
        total_quantity=Decimal("100"),
        avg_entry_price=Decimal("250"),
        avg_exit_price=Decimal("255"),
        gross_pnl=Decimal("500"),
        total_commission=Decimal("1.30"),
        total_fees=Decimal("0.04"),
        net_pnl=Decimal("498.66"),
        holding_minutes=30,
        max_abs_position=Decimal("100"),
        entry_fill_ids=["fill1"],
        exit_fill_ids=["fill2"],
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
        mae=-50.0,
        mfe=600.0,
        vwap_at_entry=249.5,
        execution_quality="",
        mistake_tag="",
    )
    defaults.update(overrides)
    return Trade(**defaults)


class TestExportTradesToDb:
    def _patch_session(self, mem_engine):
        """Return a patch context that makes export_trades_to_db use mem_engine."""
        Session = sessionmaker(bind=mem_engine)
        return patch("core_os.db.engine.SessionLocal", Session)

    def test_export_inserts_trades(self, mem_engine):
        """export_trades_to_db() inserts trade rows."""
        trades = [_make_trade()]
        with self._patch_session(mem_engine):
            export_trades_to_db(trades, "2026-04-28")

        s = sessionmaker(bind=mem_engine)()
        rows = s.query(TradeRecord).filter(TradeRecord.date == "2026-04-28").all()
        s.close()
        assert len(rows) == 1
        assert rows[0].symbol == "TSLA"
        assert rows[0].net_pnl == pytest.approx(498.66, abs=0.01)

    def test_manual_fields_preserved_on_re_derivation(self, mem_engine):
        """Manual fields (execution_quality, mistake_tag) survive clear-and-rewrite."""
        trade_id = "tr" + "a" * 62

        # First write — with manual fields already in DB (simulating user-entered values)
        s = sessionmaker(bind=mem_engine)()
        s.add(TradeRecord(
            trade_id=trade_id,
            date="2026-04-28",
            symbol="TSLA",
            direction="LONG",
            open_timestamp=datetime(2026, 4, 28, 13, 30),
            close_timestamp=datetime(2026, 4, 28, 14, 0),
            total_quantity=100.0,
            avg_entry_price=250.0,
            avg_exit_price=255.0,
            gross_pnl=500.0,
            total_commission=1.30,
            total_fees=0.04,
            net_pnl=498.66,
            holding_minutes=30,
            max_abs_position=100.0,
            entry_fill_ids=json.dumps(["fill1"]),
            exit_fill_ids=json.dumps(["fill2"]),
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
            execution_quality="4",       # manual — set by user
            mistake_tag="overtrading",   # manual — set by user
        ))
        s.commit()
        s.close()

        # Re-derive and write (pipeline runs, manual fields empty in Trade object)
        trades = [_make_trade(trade_id=trade_id, execution_quality="", mistake_tag="")]
        with self._patch_session(mem_engine):
            export_trades_to_db(trades, "2026-04-28")

        # Manual fields must survive
        s2 = sessionmaker(bind=mem_engine)()
        row = s2.query(TradeRecord).filter(TradeRecord.trade_id == trade_id).first()
        s2.close()
        assert row is not None
        assert row.execution_quality == "4", "execution_quality must survive re-derivation"
        assert row.mistake_tag == "overtrading", "mistake_tag must survive re-derivation"

    def test_clear_and_rewrite_removes_stale_trades(self, mem_engine):
        """Re-running export for a date replaces old trades."""
        trade_id_old = "old" + "x" * 61
        trade_id_new = "new" + "y" * 61

        # Insert an old trade for the date
        s = sessionmaker(bind=mem_engine)()
        s.add(TradeRecord(
            trade_id=trade_id_old,
            date="2026-04-28",
            symbol="SPY",
            direction="SHORT",
            open_timestamp=datetime(2026, 4, 28, 13, 0),
            close_timestamp=datetime(2026, 4, 28, 13, 30),
            total_quantity=50.0,
            avg_entry_price=500.0,
            avg_exit_price=498.0,
            gross_pnl=100.0,
            total_commission=0.65,
            total_fees=0.01,
            net_pnl=99.34,
            holding_minutes=30,
            max_abs_position=50.0,
            entry_fill_ids=json.dumps([]),
            exit_fill_ids=json.dumps([]),
            auction_state="", setup_tag="", trade_allowed="Y",
            location_tag="", market_state="", acceptance_type="",
            setup_quality=0, vwap_condition="", entry_type="",
            decision_quality="",
        ))
        s.commit()
        s.close()

        # Re-derive with only the new trade
        new_trade = _make_trade(trade_id=trade_id_new)
        with self._patch_session(mem_engine):
            export_trades_to_db([new_trade], "2026-04-28")

        s2 = sessionmaker(bind=mem_engine)()
        rows = s2.query(TradeRecord).filter(TradeRecord.date == "2026-04-28").all()
        s2.close()
        assert len(rows) == 1
        assert rows[0].trade_id == trade_id_new


class TestComputeSummary:
    def _make_trade_list(self) -> list:
        return [
            _make_trade(
                trade_id="tr" + "a" * 62,
                net_pnl=Decimal("200"),
                gross_pnl=Decimal("201"),
                total_commission=Decimal("0.65"),
                total_fees=Decimal("0.35"),
                open_timestamp=datetime(2026, 4, 28, 13, 30),
                close_timestamp=datetime(2026, 4, 28, 14, 0),
            ),
            _make_trade(
                trade_id="tr" + "b" * 62,
                net_pnl=Decimal("-100"),
                gross_pnl=Decimal("-99"),
                total_commission=Decimal("0.65"),
                total_fees=Decimal("0.35"),
                open_timestamp=datetime(2026, 4, 28, 14, 30),
                close_timestamp=datetime(2026, 4, 28, 15, 0),
            ),
        ]

    def test_total_trades(self):
        trades = self._make_trade_list()
        summary = _compute_summary(trades)
        assert summary["total_trades"] == 2

    def test_total_net_pnl(self):
        trades = self._make_trade_list()
        summary = _compute_summary(trades)
        assert summary["total_net_pnl"] == pytest.approx(100.0, abs=0.01)

    def test_win_rate(self):
        trades = self._make_trade_list()
        summary = _compute_summary(trades)
        assert summary["win_rate"] == "50.0%"

    def test_monthly_pnl_key_present(self):
        trades = self._make_trade_list()
        summary = _compute_summary(trades)
        assert "monthly_pnl" in summary
        assert "2026-04" in summary["monthly_pnl"]

    def test_biggest_loss_days_present(self):
        trades = self._make_trade_list()
        summary = _compute_summary(trades)
        key = "biggest_loss_days_top_5"
        assert key in summary

    def test_first_5_min_breakdown(self):
        """first_5_min and rest_of_day keys are present in summary."""
        trades = self._make_trade_list()
        summary = _compute_summary(trades)
        assert "first_5_min" in summary
        assert "rest_of_day" in summary

    def test_no_options_fills_by_default(self):
        trades = self._make_trade_list()
        summary = _compute_summary(trades)
        # No options section unless options_fills passed
        assert "options" not in summary

    def test_empty_trades(self):
        summary = _compute_summary([])
        assert summary["total_trades"] == 0
        assert summary["total_net_pnl"] == 0.0
