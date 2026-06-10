"""Tests for migrate_journal_to_sqlite.py — idempotency and field mapping."""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core_os.db.engine import Base
from core_os.db.models import FillRecord, TradeRecord


@pytest.fixture
def mem_session():
    """Isolated in-memory SQLite session."""
    eng = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(eng)
    Session = sessionmaker(bind=eng)
    session = Session()
    yield session
    session.close()


class TestMigrateJournal:
    def test_migrate_fills_idempotent(self, mem_session, tmp_path):
        """Calling migrate_fills twice inserts once, skips on second run."""
        # Create minimal journal with fills_clean sheet
        import pandas as pd

        now = datetime(2026, 4, 28, 14, 30, 0)
        data = {
            "timestamp": [now],
            "symbol": ["TSLA"],
            "side": ["BUY"],
            "quantity": [100.0],
            "price": [250.0],
            "commission": [0.65],
            "fees": [0.02],
            "broker": ["TOS"],
            "account": ["TOS_PRIMARY"],
            "order_id": ["ORD001"],
            "external_trade_id": ["ext001"],
            "raw_spread": ["STOCK"],
            "fill_id": ["abc" + "0" * 61],
        }
        journal_path = tmp_path / "journal.xlsx"
        with pd.ExcelWriter(journal_path, engine="openpyxl") as writer:
            pd.DataFrame(data).to_excel(writer, sheet_name="fills_clean", index=False)
            pd.DataFrame().to_excel(writer, sheet_name="trades_derived", index=False)

        from scripts.migrate_journal_to_sqlite import migrate_fills

        inserted1, skipped1 = migrate_fills(journal_path, mem_session, dry_run=False)
        assert inserted1 == 1
        assert skipped1 == 0

        # Second run against same DB: must be idempotent
        i2, s2 = migrate_fills(journal_path, mem_session, dry_run=False)
        assert i2 == 0
        assert s2 == 1

    def test_migrate_fills_dry_run_no_write(self, mem_session, tmp_path):
        """Dry-run should not write any rows."""
        import pandas as pd

        now = datetime(2026, 4, 28, 14, 30, 0)
        data = {
            "timestamp": [now],
            "symbol": ["TSLA"],
            "side": ["BUY"],
            "quantity": [100.0],
            "price": [250.0],
            "commission": [None],
            "fees": [None],
            "broker": ["TOS"],
            "account": ["TOS_PRIMARY"],
            "order_id": [None],
            "external_trade_id": ["ext001"],
            "raw_spread": ["STOCK"],
            "fill_id": ["abc" + "0" * 61],
        }
        journal_path = tmp_path / "journal.xlsx"
        with pd.ExcelWriter(journal_path, engine="openpyxl") as writer:
            pd.DataFrame(data).to_excel(writer, sheet_name="fills_clean", index=False)

        from scripts.migrate_journal_to_sqlite import migrate_fills

        inserted, skipped = migrate_fills(journal_path, mem_session, dry_run=True)
        assert inserted == 1   # dry-run counts but doesn't write
        assert mem_session.query(FillRecord).count() == 0

    def test_migrate_fills_skips_missing_fill_id(self, mem_session, tmp_path):
        """Rows without fill_id are skipped."""
        import pandas as pd

        now = datetime(2026, 4, 28, 14, 30, 0)
        data = {
            "timestamp": [now],
            "symbol": ["TSLA"],
            "side": ["BUY"],
            "quantity": [100.0],
            "price": [250.0],
            "commission": [None],
            "fees": [None],
            "broker": ["TOS"],
            "account": [None],
            "order_id": [None],
            "external_trade_id": [None],
            "raw_spread": ["STOCK"],
            "fill_id": [None],   # missing fill_id
        }
        journal_path = tmp_path / "journal.xlsx"
        with pd.ExcelWriter(journal_path, engine="openpyxl") as writer:
            pd.DataFrame(data).to_excel(writer, sheet_name="fills_clean", index=False)

        from scripts.migrate_journal_to_sqlite import migrate_fills

        inserted, skipped = migrate_fills(journal_path, mem_session, dry_run=False)
        assert inserted == 0
        assert skipped == 1

    def test_migrate_trades_preserves_manual_fields(self, mem_session, tmp_path):
        """Manual fields from xlsx survive migration."""
        import pandas as pd

        open_ts = datetime(2026, 4, 28, 13, 30)
        close_ts = datetime(2026, 4, 28, 14, 0)
        data = {
            "trade_id": ["tr" + "a" * 62],
            "symbol": ["TSLA"],
            "side": ["LONG"],
            "open_timestamp": [open_ts],
            "close_timestamp": [close_ts],
            "total_quantity": [100.0],
            "avg_entry_price": [250.0],
            "avg_exit_price": [255.0],
            "gross_pnl": [500.0],
            "total_commission": [1.30],
            "total_fees": [0.04],
            "net_pnl": [498.66],
            "holding_minutes": [30],
            "max_abs_position": [100.0],
            "auction_state": ["regular"],
            "setup_tag": ["vwap"],
            "trade_allowed": ["Y"],
            "location_tag": ["at_vwap"],
            "market_state": ["trend"],
            "acceptance_type": ["full"],
            "setup_quality": [3],
            "vwap_condition": ["above"],
            "entry_type": ["limit"],
            "decision_quality": ["A"],
            "mae": [-50.0],
            "mfe": [600.0],
            "vwap_at_entry": [249.5],
            "execution_quality": ["4"],      # manual field
            "mistake_tag": ["overtrading"],  # manual field
        }
        journal_path = tmp_path / "journal.xlsx"
        with pd.ExcelWriter(journal_path, engine="openpyxl") as writer:
            pd.DataFrame(data).to_excel(writer, sheet_name="trades_derived", index=False)

        from scripts.migrate_journal_to_sqlite import migrate_trades

        inserted, skipped = migrate_trades(journal_path, mem_session, dry_run=False)
        assert inserted == 1
        assert skipped == 0

        row = mem_session.query(TradeRecord).first()
        assert row is not None
        assert row.execution_quality == "4"
        assert row.mistake_tag == "overtrading"
        assert row.net_pnl == pytest.approx(498.66, abs=0.01)
