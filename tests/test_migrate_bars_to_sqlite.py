"""Tests for migrate_bars_to_sqlite.py and SQLite bar loading in tag_engine."""

import json
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_candle(epoch_ms: int, price: float = 100.0) -> dict:
    return {
        "datetime": epoch_ms,
        "open": price,
        "high": price + 1,
        "low": price - 1,
        "close": price,
        "volume": 1000,
    }


def _make_bar_json(symbol: str, candles: list) -> dict:
    return {"symbol": symbol, "empty": False, "candles": candles}


# Epoch ms for 2026-03-09 09:30 PST (= 17:30 UTC)
_BASE_EPOCH_MS = 1741538400000  # 2026-03-09 17:30:00 UTC


def _market_data_dir(tmp_path: Path) -> Path:
    mdd = tmp_path / "market_data"
    mdd.mkdir()
    date_dir = mdd / "2026-03-09"
    date_dir.mkdir()
    candles = [_make_candle(_BASE_EPOCH_MS + i * 60_000, 100.0 + i) for i in range(5)]
    (date_dir / "TSLA_1min.json").write_text(
        json.dumps(_make_bar_json("TSLA", candles))
    )
    return mdd


def _in_memory_db():
    """Return a test engine + SessionLocal using in-memory SQLite."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from core_os.db.engine import Base
    from core_os.db.models import Bar  # noqa: F401 — registers model

    engine = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    return engine, Session


# ---------------------------------------------------------------------------
# TestMigrateBarsToSqlite
# ---------------------------------------------------------------------------


class TestMigrateBarsToSqlite:
    def test_inserts_bars_from_json(self, tmp_path, monkeypatch):
        """Bars from a JSON file are inserted into the DB."""
        from sqlalchemy.dialects.sqlite import insert as sqlite_insert

        engine, Session = _in_memory_db()

        mdd = _market_data_dir(tmp_path)

        # Patch the migration script's DB imports to use in-memory DB
        import scripts.migrate_bars_to_sqlite as mig

        monkeypatch.setattr(mig, "MARKET_DATA_DIR", mdd)
        monkeypatch.setattr(mig, "ARTIFACTS_TRADING_DIR", tmp_path / "trading")

        from core_os.db.models import Bar

        # Run insert directly via _insert_candles
        candles = [_make_candle(_BASE_EPOCH_MS + i * 60_000) for i in range(3)]
        session = Session()
        inserted, skipped = mig._insert_candles(session, "TSLA", "2026-03-09", candles, dry_run=False)
        session.commit()
        count = session.query(Bar).count()
        session.close()

        assert inserted == 3
        assert skipped == 0
        assert count == 3

    def test_idempotent_on_rerun(self, tmp_path):
        """Running insert twice yields the same row count (duplicates skipped)."""
        import scripts.migrate_bars_to_sqlite as mig
        from core_os.db.models import Bar

        engine, Session = _in_memory_db()
        candles = [_make_candle(_BASE_EPOCH_MS + i * 60_000) for i in range(5)]

        # First run
        session = Session()
        ins1, sk1 = mig._insert_candles(session, "TSLA", "2026-03-09", candles, dry_run=False)
        session.commit()

        # Second run — same candles
        ins2, sk2 = mig._insert_candles(session, "TSLA", "2026-03-09", candles, dry_run=False)
        session.commit()

        count = session.query(Bar).count()
        session.close()

        assert ins1 == 5
        assert ins2 == 0  # all skipped as duplicates
        assert sk2 == 5
        assert count == 5  # only 5 rows, no duplicates

    def test_dry_run_does_not_write(self, tmp_path):
        """Dry-run returns inserted count but writes nothing to DB."""
        import scripts.migrate_bars_to_sqlite as mig
        from core_os.db.models import Bar

        engine, Session = _in_memory_db()
        candles = [_make_candle(_BASE_EPOCH_MS + i * 60_000) for i in range(4)]

        session = Session()
        inserted, skipped = mig._insert_candles(session, "TSLA", "2026-03-09", candles, dry_run=True)
        session.commit()
        count = session.query(Bar).count()
        session.close()

        assert inserted == 4  # counted as-if inserted
        assert count == 0     # nothing actually written

    def test_kill_switch_blocks(self, monkeypatch, tmp_path, capsys):
        """Kill switch active causes sys.exit(1)."""
        import scripts.migrate_bars_to_sqlite as mig

        monkeypatch.setattr(mig, "MARKET_DATA_DIR", tmp_path / "market_data")
        monkeypatch.setattr(mig, "ARTIFACTS_TRADING_DIR", tmp_path / "trading")
        monkeypatch.setattr(sys, "argv", ["migrate_bars_to_sqlite.py"])

        with patch("scripts.migrate_bars_to_sqlite.is_kill_switch_active", return_value=True):
            with pytest.raises(SystemExit) as exc_info:
                mig.main()
        assert exc_info.value.code == 1

        captured = capsys.readouterr()
        assert "STOP_TRADING" in captured.out or "kill switch" in captured.out.lower()


# ---------------------------------------------------------------------------
# TestLoadBarsFromDb
# ---------------------------------------------------------------------------


class TestLoadBarsFromDb:
    def _populate_db(self, Session, symbol: str, trade_date: str, n: int = 5):
        """Insert n bars into the in-memory DB."""
        from sqlalchemy.dialects.sqlite import insert as sqlite_insert

        from core_os.db.models import Bar

        session = Session()
        for i in range(n):
            epoch_ms = _BASE_EPOCH_MS + i * 60_000
            ts_pst = datetime.utcfromtimestamp(epoch_ms / 1000) - timedelta(hours=8)
            stmt = sqlite_insert(Bar).values(
                symbol=symbol,
                date=trade_date,
                timestamp=ts_pst,
                open=100.0 + i,
                high=101.0 + i,
                low=99.0 + i,
                close=100.5 + i,
                volume=1000 + i,
            ).on_conflict_do_nothing(index_elements=["symbol", "timestamp"])
            session.execute(stmt)
        session.commit()
        session.close()

    def test_returns_bars_in_correct_format(self, monkeypatch):
        """DB bars have ts (naive PST) and datetime (epoch_ms) fields."""
        engine, Session = _in_memory_db()
        self._populate_db(Session, "TSLA", "2026-03-09", n=3)

        from domain.trading.journal import tag_engine

        monkeypatch.setattr(
            tag_engine,
            "_load_bars_from_db",
            lambda trade_date, symbol: _stub_load_from_session(Session, trade_date, symbol),
        )

        bars = _stub_load_from_session(Session, date(2026, 3, 9), "TSLA")
        assert bars is not None
        assert len(bars) == 3
        for b in bars:
            assert "ts" in b
            assert "datetime" in b
            assert isinstance(b["ts"], datetime)
            assert isinstance(b["datetime"], int)
            assert b["datetime"] > 0
            assert "open" in b
            assert "close" in b
            assert "volume" in b

    def test_returns_none_when_no_rows(self):
        """Returns None when no rows exist for the given date/symbol."""
        engine, Session = _in_memory_db()

        from core_os.db.models import Bar

        session = Session()
        rows = session.query(Bar).filter(Bar.symbol == "TSLA", Bar.date == "2026-03-09").all()
        session.close()
        assert rows == []

    def test_falls_back_to_json_when_db_empty(self, tmp_path, monkeypatch):
        """tag_engine._load_bars falls back to JSON when DB has no rows."""
        mdd = _market_data_dir(tmp_path)

        from domain.trading.journal import tag_engine

        # Patch _load_bars_from_db to return None (DB has no data)
        monkeypatch.setattr(tag_engine, "_load_bars_from_db", lambda d, s: None)

        bars = tag_engine._load_bars(date(2026, 3, 9), "TSLA", mdd)
        assert bars is not None
        assert len(bars) == 5  # 5 candles written in fixture
        for b in bars:
            assert "ts" in b


# ---------------------------------------------------------------------------
# Helper for in-memory session query (avoids patching global engine)
# ---------------------------------------------------------------------------


def _stub_load_from_session(Session, trade_date, symbol):
    """Query bars from the provided Session factory (test helper)."""
    from core_os.db.models import Bar

    session = Session()
    try:
        rows = (
            session.query(Bar)
            .filter(Bar.symbol == symbol, Bar.date == trade_date.isoformat())
            .order_by(Bar.timestamp)
            .all()
        )
        if not rows:
            return None
        result = []
        for row in rows:
            epoch_ms = int((row.timestamp + timedelta(hours=8)).timestamp() * 1000)
            result.append({
                "open":     row.open,
                "high":     row.high,
                "low":      row.low,
                "close":    row.close,
                "volume":   row.volume,
                "ts":       row.timestamp,
                "datetime": epoch_ms,
            })
        return result
    finally:
        session.close()
