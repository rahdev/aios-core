"""Tests for scripts/journal_integrity_check.py."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core_os.db.engine import Base
from core_os.db.models import FillRecord, TradeRecord


@pytest.fixture
def mem_session():
    eng = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(eng)
    Session = sessionmaker(bind=eng)
    session = Session()
    yield session
    session.close()


def _make_fill_xlsx(tmp_path: Path, count: int, include_null_id: bool = False) -> Path:
    rows = [{"fill_id": f"fid_{i}", "symbol": "TSLA"} for i in range(count)]
    if include_null_id:
        rows.append({"fill_id": None, "symbol": "TSLA"})
    df = pd.DataFrame(rows)
    p = tmp_path / "journal.xlsx"
    with pd.ExcelWriter(str(p), engine="openpyxl") as w:
        df.to_excel(w, sheet_name="fills_clean", index=False)
        pd.DataFrame(columns=["trade_id", "net_pnl", "execution_quality", "mistake_tag"]).to_excel(
            w, sheet_name="trades_derived", index=False
        )
    return p


def _add_fills(session, count: int) -> None:
    from datetime import datetime, timezone
    for i in range(count):
        session.add(FillRecord(
            fill_id=f"fid_{i}",
            date="2026-05-01",
            timestamp=datetime(2026, 5, 1, 14, 0, 0, tzinfo=timezone.utc),
            symbol="TSLA",
            side="BUY",
            quantity=100.0,
            price=250.0,
        ))
    session.commit()


class TestCheckFillCounts:
    def test_clean_when_counts_match(self, mem_session, tmp_path):
        from scripts.journal_integrity_check import _check_fill_counts
        _add_fills(mem_session, 3)
        journal = _make_fill_xlsx(tmp_path, 3)
        line, flag = _check_fill_counts(journal, mem_session)
        assert not flag
        assert "delta: +0" in line

    def test_flags_when_sqlite_fewer(self, mem_session, tmp_path):
        from scripts.journal_integrity_check import _check_fill_counts
        _add_fills(mem_session, 2)
        journal = _make_fill_xlsx(tmp_path, 3)
        line, flag = _check_fill_counts(journal, mem_session)
        assert flag
        assert "⚠️" in line

    def test_flags_when_sqlite_more(self, mem_session, tmp_path):
        from scripts.journal_integrity_check import _check_fill_counts
        _add_fills(mem_session, 4)
        journal = _make_fill_xlsx(tmp_path, 3)
        line, flag = _check_fill_counts(journal, mem_session)
        assert flag

    def test_null_fill_ids_excluded_from_xlsx_count(self, mem_session, tmp_path):
        from scripts.journal_integrity_check import _check_fill_counts
        _add_fills(mem_session, 3)
        journal = _make_fill_xlsx(tmp_path, 3, include_null_id=True)
        line, flag = _check_fill_counts(journal, mem_session)
        assert not flag
        assert "delta: +0" in line


class TestCheckPipelineErrors:
    def test_no_log_found(self, tmp_path, monkeypatch):
        from scripts.journal_integrity_check import _check_pipeline_errors
        import scripts.journal_integrity_check as jic
        monkeypatch.setattr(jic, "_PROJECT_ROOT", tmp_path)
        (tmp_path / "artifacts" / "logs").mkdir(parents=True)
        line, flag = _check_pipeline_errors()
        assert not flag
        assert "No log found" in line

    def test_clean_log(self, tmp_path, monkeypatch):
        from scripts.journal_integrity_check import _check_pipeline_errors
        import scripts.journal_integrity_check as jic
        monkeypatch.setattr(jic, "_PROJECT_ROOT", tmp_path)
        log_dir = tmp_path / "artifacts" / "logs"
        log_dir.mkdir(parents=True)
        (log_dir / "daily_pipeline_20260501_131503.log").write_text("All good\n")
        line, flag = _check_pipeline_errors()
        assert not flag
        assert "None" in line

    def test_flags_warning_in_log(self, tmp_path, monkeypatch):
        from scripts.journal_integrity_check import _check_pipeline_errors
        import scripts.journal_integrity_check as jic
        monkeypatch.setattr(jic, "_PROJECT_ROOT", tmp_path)
        log_dir = tmp_path / "artifacts" / "logs"
        log_dir.mkdir(parents=True)
        (log_dir / "daily_pipeline_20260501_131503.log").write_text(
            "WARNING: export_trades_to_db failed (xlsx still written): some error\n"
        )
        line, flag = _check_pipeline_errors()
        assert flag
        assert "⚠️" in line


class TestSendTelegram:
    def test_fail_open_on_missing_creds(self, monkeypatch):
        """_send_telegram never raises even with no credentials."""
        import scripts.journal_integrity_check as jic
        monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
        monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
        jic._send_telegram("test message")  # must not raise
