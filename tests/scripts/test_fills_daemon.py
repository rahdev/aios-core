"""Unit tests for scripts/fills_daemon.py — no live API calls."""
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core_os.db.engine import Base
from core_os.db.models import IntradayFill
from scripts.fills_daemon import (
    _save_snapshot,
    _upsert_fills,
    _validate_transactions,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def in_memory_session(monkeypatch):
    """Patch SessionLocal to use an isolated in-memory SQLite DB."""
    engine = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)

    monkeypatch.setattr("scripts.fills_daemon.SessionLocal", Session)
    session = Session()
    yield session
    session.close()
    Base.metadata.drop_all(engine)


def _make_fill(**overrides):
    """Return a mock Fill object."""
    defaults = {
        "external_trade_id": "schwab_123456",
        "timestamp": datetime(2026, 4, 28, 14, 30, tzinfo=timezone.utc),
        "symbol": "TSLA",
        "side": "BUY",
        "quantity": 100,
        "price": 250.50,
        "account": "TOS_PRIMARY",
    }
    defaults.update(overrides)
    obj = mock.MagicMock()
    for k, v in defaults.items():
        setattr(obj, k, v)
    return obj


def _valid_txn(**overrides) -> dict:
    txn = {
        "activityId": 123456,
        "time": "2026-04-28T14:30:00+0000",
        "type": "TRADE",
        "netAmount": -25050.0,
        "transferItems": [
            {
                "amount": 100,
                "positionEffect": "OPENING",
                "price": 250.50,
                "instrument": {"symbol": "TSLA", "assetType": "EQUITY"},
            }
        ],
    }
    txn.update(overrides)
    return txn


# ---------------------------------------------------------------------------
# Kill switch
# ---------------------------------------------------------------------------

class TestKillSwitch:
    def test_exits_when_kill_switch_active(self, tmp_path):
        kill_file = tmp_path / "STOP_TRADING"
        kill_file.touch()
        with mock.patch("scripts.fills_daemon.is_kill_switch_active", return_value=True):
            with pytest.raises(SystemExit) as exc_info:
                from scripts.fills_daemon import main
                with mock.patch("sys.argv", ["fills_daemon.py"]):
                    main()
            assert exc_info.value.code == 0


# ---------------------------------------------------------------------------
# Schema validation
# ---------------------------------------------------------------------------

class TestSchemaValidation:
    def test_valid_transaction_passes(self):
        _validate_transactions([_valid_txn()])  # must not raise

    def test_missing_activity_id_raises(self):
        import jsonschema
        bad = _valid_txn()
        del bad["activityId"]
        with pytest.raises(jsonschema.ValidationError):
            _validate_transactions([bad])

    def test_missing_transfer_items_raises(self):
        import jsonschema
        bad = _valid_txn()
        del bad["transferItems"]
        with pytest.raises(jsonschema.ValidationError):
            _validate_transactions([bad])

    def test_empty_list_is_valid(self):
        _validate_transactions([])  # must not raise


# ---------------------------------------------------------------------------
# Idempotent upsert
# ---------------------------------------------------------------------------

class TestUpsertIdempotent:
    def test_second_upsert_of_same_fill_adds_zero(self, in_memory_session):
        fill = _make_fill()
        today = date(2026, 4, 28)
        fetched_at = datetime(2026, 4, 28, 14, 30, tzinfo=timezone.utc)

        added1, skipped1 = _upsert_fills([fill], today, fetched_at)
        added2, skipped2 = _upsert_fills([fill], today, fetched_at)

        assert added1 == 1
        assert skipped1 == 0
        assert added2 == 0
        assert skipped2 == 1

    def test_distinct_fills_all_added(self, in_memory_session):
        fills = [
            _make_fill(external_trade_id="schwab_1", symbol="TSLA"),
            _make_fill(external_trade_id="schwab_2", symbol="NVDA"),
        ]
        today = date(2026, 4, 28)
        fetched_at = datetime(2026, 4, 28, 14, 30, tzinfo=timezone.utc)

        added, skipped = _upsert_fills(fills, today, fetched_at)

        assert added == 2
        assert skipped == 0

    def test_dry_run_writes_nothing(self, in_memory_session):
        fill = _make_fill()
        today = date(2026, 4, 28)
        fetched_at = datetime(2026, 4, 28, 14, 30, tzinfo=timezone.utc)

        added, skipped = _upsert_fills([fill], today, fetched_at, dry_run=True)

        assert added == 1   # reported as if they would be added
        assert skipped == 0
        count = in_memory_session.query(IntradayFill).count()
        assert count == 0   # nothing actually written


# ---------------------------------------------------------------------------
# Input snapshot
# ---------------------------------------------------------------------------

class TestInputSnapshot:
    def test_snapshot_written_to_correct_path(self, tmp_path):
        raw = [_valid_txn()]
        fetch_ts = datetime(2026, 4, 28, 14, 35, 10, tzinfo=timezone.utc)

        with mock.patch("scripts.fills_daemon.SNAPSHOT_BASE", tmp_path):
            path = _save_snapshot(raw, fetch_ts)

        assert path.exists()
        assert path.parent.name == "2026-04-28"
        assert path.name == "143510_raw.json"
        written = json.loads(path.read_text())
        assert written == raw

    def test_snapshot_directory_created_if_missing(self, tmp_path):
        raw = [_valid_txn()]
        fetch_ts = datetime(2026, 4, 28, 9, 0, 0, tzinfo=timezone.utc)

        with mock.patch("scripts.fills_daemon.SNAPSHOT_BASE", tmp_path / "new_dir"):
            path = _save_snapshot(raw, fetch_ts)

        assert path.exists()
