"""Unit tests for the IntradayFill ORM model — insert/query round-trip."""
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
from core_os.db.models import IntradayFill


@pytest.fixture
def in_memory_session():
    """Create an isolated in-memory SQLite engine with all tables."""
    eng = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(eng)
    Session = sessionmaker(bind=eng)
    session = Session()
    yield session
    session.close()
    Base.metadata.drop_all(eng)


def _make_fill(**overrides) -> dict:
    defaults = {
        "date":               "2026-04-28",
        "external_trade_id":  "schwab_123456",
        "timestamp":          datetime(2026, 4, 28, 14, 30, tzinfo=timezone.utc),
        "symbol":             "TSLA",
        "side":               "BUY",
        "quantity":           100,
        "price":              250.50,
        "account":            "TOS_PRIMARY",
        "fetched_at":         datetime(2026, 4, 28, 14, 30, tzinfo=timezone.utc),
    }
    defaults.update(overrides)
    return defaults


class TestIntradayFillModel:
    def test_insert_and_query_round_trip(self, in_memory_session):
        row = IntradayFill(**_make_fill())
        in_memory_session.add(row)
        in_memory_session.commit()

        fetched = in_memory_session.query(IntradayFill).first()
        assert fetched is not None
        assert fetched.symbol             == "TSLA"
        assert fetched.side               == "BUY"
        assert fetched.quantity           == 100
        assert abs(fetched.price - 250.50) < 1e-6
        assert fetched.external_trade_id  == "schwab_123456"
        assert fetched.account            == "TOS_PRIMARY"

    def test_unique_constraint_on_external_trade_id(self, in_memory_session):
        row1 = IntradayFill(**_make_fill())
        row2 = IntradayFill(**_make_fill())  # same external_trade_id
        in_memory_session.add(row1)
        in_memory_session.commit()

        in_memory_session.add(row2)
        with pytest.raises(IntegrityError):
            in_memory_session.commit()

    def test_nullable_account(self, in_memory_session):
        row = IntradayFill(**_make_fill(account=None))
        in_memory_session.add(row)
        in_memory_session.commit()

        fetched = in_memory_session.query(IntradayFill).first()
        assert fetched.account is None

    def test_repr(self, in_memory_session):
        row = IntradayFill(**_make_fill())
        in_memory_session.add(row)
        in_memory_session.commit()

        fetched = in_memory_session.query(IntradayFill).first()
        r = repr(fetched)
        assert "TSLA" in r
        assert "BUY" in r
        assert "schwab_123456" in r
