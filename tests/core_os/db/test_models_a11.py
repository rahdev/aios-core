"""Unit tests for FillRecord and TradeRecord ORM models (Phase A11)."""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from core_os.db.engine import Base
from core_os.db.models import FillRecord, TradeRecord


@pytest.fixture
def mem_session():
    """Isolated in-memory SQLite session with all tables."""
    eng = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(eng)
    Session = sessionmaker(bind=eng)
    session = Session()
    yield session
    session.close()
    Base.metadata.drop_all(eng)


# ---------------------------------------------------------------------------
# FillRecord tests
# ---------------------------------------------------------------------------

def _make_fill_record(**overrides) -> FillRecord:
    defaults = dict(
        fill_id="abc123def456" * 5 + "ab",   # 64-char hex-like
        date="2026-04-28",
        timestamp=datetime(2026, 4, 28, 14, 30, tzinfo=timezone.utc),
        symbol="TSLA",
        side="BUY",
        quantity=100.0,
        price=250.50,
        commission=0.65,
        fees=0.02,
        broker="TOS",
        account="TOS_PRIMARY",
        order_id="ORD001",
        raw_spread="STOCK",
    )
    defaults.update(overrides)
    return FillRecord(**defaults)


class TestFillRecord:
    def test_insert_and_query(self, mem_session):
        mem_session.add(_make_fill_record())
        mem_session.commit()

        row = mem_session.query(FillRecord).first()
        assert row is not None
        assert row.symbol == "TSLA"
        assert row.side == "BUY"
        assert abs(row.quantity - 100.0) < 1e-9
        assert abs(row.price - 250.50) < 1e-6
        assert row.raw_spread == "STOCK"
        assert row.date == "2026-04-28"

    def test_fill_id_unique_constraint(self, mem_session):
        fill_id = "abc123def456" * 5 + "ab"
        mem_session.add(_make_fill_record(fill_id=fill_id))
        mem_session.commit()

        mem_session.add(_make_fill_record(fill_id=fill_id))
        with pytest.raises(IntegrityError):
            mem_session.commit()

    def test_nullable_fields(self, mem_session):
        mem_session.add(_make_fill_record(commission=None, fees=None, broker=None,
                                          account=None, order_id=None, raw_spread=None))
        mem_session.commit()
        row = mem_session.query(FillRecord).first()
        assert row.commission is None
        assert row.fees is None
        assert row.broker is None
        assert row.raw_spread is None

    def test_repr(self, mem_session):
        r = _make_fill_record()
        mem_session.add(r)
        mem_session.commit()
        row = mem_session.query(FillRecord).first()
        s = repr(row)
        assert "TSLA" in s
        assert "BUY" in s

    def test_different_fill_ids_allowed(self, mem_session):
        mem_session.add(_make_fill_record(fill_id="a" * 64))
        mem_session.add(_make_fill_record(fill_id="b" * 64))
        mem_session.commit()
        assert mem_session.query(FillRecord).count() == 2


# ---------------------------------------------------------------------------
# TradeRecord tests
# ---------------------------------------------------------------------------

def _make_trade_record(**overrides) -> TradeRecord:
    defaults = dict(
        trade_id="tr" + "a" * 62,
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
        setup_tag="vwap_acceptance",
        trade_allowed="Y",
        location_tag="at_vwap",
        market_state="trend_up",
        acceptance_type="full",
        setup_quality=3,
        vwap_condition="above",
        entry_type="limit",
        decision_quality="A",
        mae=-50.0,
        mfe=600.0,
        vwap_at_entry=249.50,
    )
    defaults.update(overrides)
    return TradeRecord(**defaults)


class TestTradeRecord:
    def test_insert_and_query(self, mem_session):
        mem_session.add(_make_trade_record())
        mem_session.commit()

        row = mem_session.query(TradeRecord).first()
        assert row is not None
        assert row.symbol == "TSLA"
        assert row.direction == "LONG"
        assert abs(row.net_pnl - 498.66) < 1e-6
        assert row.holding_minutes == 30
        assert row.setup_quality == 3

    def test_trade_id_unique_constraint(self, mem_session):
        tid = "tr" + "a" * 62
        mem_session.add(_make_trade_record(trade_id=tid))
        mem_session.commit()

        mem_session.add(_make_trade_record(trade_id=tid))
        with pytest.raises(IntegrityError):
            mem_session.commit()

    def test_manual_fields_nullable(self, mem_session):
        mem_session.add(_make_trade_record(execution_quality=None, mistake_tag=None))
        mem_session.commit()
        row = mem_session.query(TradeRecord).first()
        assert row.execution_quality is None
        assert row.mistake_tag is None

    def test_manual_fields_stored(self, mem_session):
        mem_session.add(_make_trade_record(execution_quality="4", mistake_tag="overtrading"))
        mem_session.commit()
        row = mem_session.query(TradeRecord).first()
        assert row.execution_quality == "4"
        assert row.mistake_tag == "overtrading"

    def test_entry_exit_fill_ids_json(self, mem_session):
        entry_ids = ["fill_a", "fill_b"]
        exit_ids = ["fill_c"]
        mem_session.add(_make_trade_record(
            entry_fill_ids=json.dumps(entry_ids),
            exit_fill_ids=json.dumps(exit_ids),
        ))
        mem_session.commit()
        row = mem_session.query(TradeRecord).first()
        assert json.loads(row.entry_fill_ids) == entry_ids
        assert json.loads(row.exit_fill_ids) == exit_ids

    def test_repr(self, mem_session):
        mem_session.add(_make_trade_record())
        mem_session.commit()
        row = mem_session.query(TradeRecord).first()
        s = repr(row)
        assert "TSLA" in s
        assert "LONG" in s
