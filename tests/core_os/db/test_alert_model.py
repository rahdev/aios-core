"""Unit tests for the Alert ORM model — insert/query round-trip."""
import sys
from datetime import datetime
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core_os.db.engine import Base
from core_os.db.models import Alert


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


def _make_alert(**overrides) -> dict:
    defaults = {
        "symbol":          "TSLA",
        "fired_at":        datetime(2026, 4, 22, 6, 39),
        "pattern_type":    "vwap_acceptance",
        "direction":       "LONG",
        "reference_level": 365.0,
        "current_price":   365.50,
        "location_tag":    "vwap",
        "acceptance_type": "acceptance",
        "setup_tag":       "pullback",
        "market_state":    "trend",
        "auction_state":   "opening",
        "edge_signal":     "POSITIVE_EDGE",
        "expectancy":      0.45,
        "win_rate":        0.62,
        "recommendation":  "TRADE",
        "dry_run":         0,
    }
    defaults.update(overrides)
    return defaults


class TestAlertModel:
    def test_insert_and_query_round_trip(self, in_memory_session):
        data = _make_alert()
        alert = Alert(**data)
        in_memory_session.add(alert)
        in_memory_session.commit()

        fetched = in_memory_session.query(Alert).first()
        assert fetched is not None
        assert fetched.symbol          == "TSLA"
        assert fetched.pattern_type    == "vwap_acceptance"
        assert fetched.direction       == "LONG"
        assert fetched.reference_level == 365.0
        assert fetched.current_price   == 365.50
        assert fetched.edge_signal     == "POSITIVE_EDGE"
        assert abs(fetched.expectancy - 0.45) < 1e-6
        assert abs(fetched.win_rate   - 0.62) < 1e-6
        assert fetched.recommendation  == "TRADE"
        assert fetched.dry_run         == 0

    def test_multiple_alerts_same_timestamp_allowed(self, in_memory_session):
        ts = datetime(2026, 4, 22, 6, 39)
        alert1 = Alert(**_make_alert(fired_at=ts, direction="LONG"))
        alert2 = Alert(**_make_alert(fired_at=ts, direction="SHORT"))
        in_memory_session.add_all([alert1, alert2])
        in_memory_session.commit()

        count = in_memory_session.query(Alert).count()
        assert count == 2, "Both alerts with same timestamp must be stored (no UniqueConstraint)"

    def test_dry_run_flag_stored(self, in_memory_session):
        alert = Alert(**_make_alert(dry_run=1))
        in_memory_session.add(alert)
        in_memory_session.commit()

        fetched = in_memory_session.query(Alert).first()
        assert fetched.dry_run == 1

    def test_none_edge_fields_stored_as_null(self, in_memory_session):
        alert = Alert(**_make_alert(edge_signal=None, expectancy=None, win_rate=None))
        in_memory_session.add(alert)
        in_memory_session.commit()

        fetched = in_memory_session.query(Alert).first()
        assert fetched.edge_signal is None
        assert fetched.expectancy  is None
        assert fetched.win_rate    is None

    def test_repr(self, in_memory_session):
        alert = Alert(**_make_alert())
        in_memory_session.add(alert)
        in_memory_session.commit()

        fetched = in_memory_session.query(Alert).first()
        r = repr(fetched)
        assert "TSLA" in r
        assert "LONG" in r
        assert "TRADE" in r
