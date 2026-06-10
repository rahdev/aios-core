"""
Unit tests for scripts/run_daily_update.py (Phase WF4).

Tests cover:
  - Input validation: missing CSV → exit 1; CSV file not found → exit 1;
    workbook not found → exit 1
  - Backup: default creates copy2 to timestamped path; --no-backup skips;
    --backup-dir overrides path; backup I/O error → exit 1
  - Import step: import_fills called with correct args; stdout contains counts
  - Derive step: load_workbook, read_fills(stock_only=True), validate_daily_flat,
    derive_trades, export_trades, wb.save called in correct order
  - Flat violation: validate_daily_flat raises ValueError → exit 1;
    derive/export/save NOT called
  - All file I/O and openpyxl mocked; no real workbook required
"""

import argparse
import io
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import pytest

from scripts.run_daily_update import run_daily_update


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _args(
    csv_path="data/input/fills.csv",
    workbook="data/output/journal.xlsx",
    account=None,
    no_backup=False,
    backup_dir="backups",
    source_tz="America/Los_Angeles",
) -> argparse.Namespace:
    """Build a minimal Namespace matching the parser output."""
    return argparse.Namespace(
        csv_path=Path(csv_path),
        workbook=Path(workbook),
        account=account,
        no_backup=no_backup,
        backup_dir=Path(backup_dir),
        source_tz=source_tz,
    )


# ---------------------------------------------------------------------------
# TestInputValidation
# ---------------------------------------------------------------------------


class TestInputValidation(unittest.TestCase):
    def test_missing_csv_exits_1(self):
        """CSV path does not exist → exit 1 before any other work."""
        args = _args(csv_path="nonexistent.csv")
        with patch.object(Path, "exists", side_effect=lambda: False):
            with self.assertRaises(SystemExit) as ctx:
                run_daily_update(args)
        self.assertEqual(ctx.exception.code, 1)

    def test_csv_file_not_found_exits_1(self, tmp_path=None):
        """CSV path exists check fails → exit 1."""
        # Simulate csv missing, workbook present; force CSV path (no Schwab creds)
        def exists_side_effect(self_path):
            return str(self_path).endswith("journal.xlsx")

        with patch("scripts.run_daily_update.os.getenv", return_value=None), \
             patch.object(Path, "exists", exists_side_effect):
            with self.assertRaises(SystemExit) as ctx:
                run_daily_update(_args())
        self.assertEqual(ctx.exception.code, 1)

    def test_workbook_not_found_exits_1(self):
        """Workbook path does not exist → exit 1 before backup/import."""
        def exists_side_effect(self_path):
            # csv exists, workbook does not
            return str(self_path).endswith("fills.csv")

        with patch.object(Path, "exists", exists_side_effect):
            with self.assertRaises(SystemExit) as ctx:
                run_daily_update(_args())
        self.assertEqual(ctx.exception.code, 1)

    def test_missing_workbook_no_import_called(self):
        """import_fills must NOT be called when workbook is missing."""
        def exists_side_effect(self_path):
            return str(self_path).endswith("fills.csv")

        with patch.object(Path, "exists", exists_side_effect), \
             patch("scripts.run_daily_update.import_fills") as mock_import:
            with self.assertRaises(SystemExit):
                run_daily_update(_args())
        mock_import.assert_not_called()


# ---------------------------------------------------------------------------
# TestBackup
# ---------------------------------------------------------------------------


class TestBackup(unittest.TestCase):
    def _make_args(self, **kwargs):
        return _args(**kwargs)

    @patch("scripts.run_daily_update.os.getenv", return_value=None)
    @patch("scripts.run_daily_update.export_trades")
    @patch("scripts.run_daily_update.derive_trades", return_value=[])
    @patch("scripts.run_daily_update.validate_daily_flat")
    @patch("scripts.run_daily_update.read_fills", return_value=[])
    @patch("scripts.run_daily_update.load_workbook")
    @patch("scripts.run_daily_update.import_fills", return_value=(5, 2))
    @patch("scripts.run_daily_update.shutil.copy2")
    @patch("scripts.run_daily_update.datetime")
    @patch.object(Path, "mkdir")
    @patch.object(Path, "exists", return_value=True)
    def test_backup_default_creates_copy(
        self, mock_exists, mock_mkdir, mock_dt, mock_copy2,
        mock_import, mock_wb, mock_read, mock_validate, mock_derive, mock_export, mock_getenv
    ):
        """Default: shutil.copy2 called with timestamped backup path."""
        mock_dt.now.return_value.strftime.return_value = "20260304_090000"
        mock_wb.return_value.sheetnames = ["fills_clean"]
        mock_wb.return_value.__getitem__ = MagicMock(return_value=MagicMock())

        run_daily_update(self._make_args())

        mock_copy2.assert_called_once()
        dest_arg = mock_copy2.call_args[0][1]
        assert "20260304_090000" in str(dest_arg)
        assert "journal" in str(dest_arg)

    @patch("scripts.run_daily_update.os.getenv", return_value=None)
    @patch("scripts.run_daily_update.export_trades")
    @patch("scripts.run_daily_update.derive_trades", return_value=[])
    @patch("scripts.run_daily_update.validate_daily_flat")
    @patch("scripts.run_daily_update.read_fills", return_value=[])
    @patch("scripts.run_daily_update.load_workbook")
    @patch("scripts.run_daily_update.import_fills", return_value=(0, 0))
    @patch("scripts.run_daily_update.shutil.copy2")
    @patch.object(Path, "exists", return_value=True)
    def test_no_backup_skips_copy(
        self, mock_exists, mock_copy2, mock_import,
        mock_wb, mock_read, mock_validate, mock_derive, mock_export, mock_getenv
    ):
        """--no-backup: shutil.copy2 is NOT called."""
        mock_wb.return_value.sheetnames = ["fills_clean"]
        mock_wb.return_value.__getitem__ = MagicMock(return_value=MagicMock())

        run_daily_update(self._make_args(no_backup=True))

        mock_copy2.assert_not_called()

    @patch("scripts.run_daily_update.os.getenv", return_value=None)
    @patch("scripts.run_daily_update.export_trades")
    @patch("scripts.run_daily_update.derive_trades", return_value=[])
    @patch("scripts.run_daily_update.validate_daily_flat")
    @patch("scripts.run_daily_update.read_fills", return_value=[])
    @patch("scripts.run_daily_update.load_workbook")
    @patch("scripts.run_daily_update.import_fills", return_value=(0, 0))
    @patch("scripts.run_daily_update.shutil.copy2")
    @patch("scripts.run_daily_update.datetime")
    @patch.object(Path, "mkdir")
    @patch.object(Path, "exists", return_value=True)
    def test_custom_backup_dir(
        self, mock_exists, mock_mkdir, mock_dt, mock_copy2,
        mock_import, mock_wb, mock_read, mock_validate, mock_derive, mock_export, mock_getenv
    ):
        """--backup-dir overrides the backup destination directory."""
        mock_dt.now.return_value.strftime.return_value = "20260304_090000"
        mock_wb.return_value.sheetnames = ["fills_clean"]
        mock_wb.return_value.__getitem__ = MagicMock(return_value=MagicMock())

        run_daily_update(self._make_args(backup_dir="custom_backups"))

        dest_arg = mock_copy2.call_args[0][1]
        assert "custom_backups" in str(dest_arg)

    @patch("scripts.run_daily_update.import_fills")
    @patch("scripts.run_daily_update.shutil.copy2", side_effect=OSError("disk full"))
    @patch("scripts.run_daily_update.datetime")
    @patch.object(Path, "mkdir")
    @patch.object(Path, "exists", return_value=True)
    def test_backup_io_error_exits_1(
        self, mock_exists, mock_mkdir, mock_dt, mock_copy2, mock_import
    ):
        """Backup I/O error → exit 1; import NOT called."""
        mock_dt.now.return_value.strftime.return_value = "20260304_090000"

        with self.assertRaises(SystemExit) as ctx:
            run_daily_update(self._make_args())
        self.assertEqual(ctx.exception.code, 1)
        mock_import.assert_not_called()


# ---------------------------------------------------------------------------
# TestImportStep
# ---------------------------------------------------------------------------


class TestImportStep(unittest.TestCase):
    @patch("scripts.run_daily_update.export_trades")
    @patch("scripts.run_daily_update.derive_trades", return_value=[])
    @patch("scripts.run_daily_update.validate_daily_flat")
    @patch("scripts.run_daily_update.read_fills", return_value=[])
    @patch("scripts.run_daily_update.load_workbook")
    @patch("scripts.run_daily_update.import_fills", return_value=(10, 3))
    @patch("scripts.run_daily_update.shutil.copy2")
    @patch("scripts.run_daily_update.datetime")
    @patch.object(Path, "mkdir")
    @patch.object(Path, "exists", return_value=True)
    def test_import_fills_called_with_correct_args(
        self, mock_exists, mock_mkdir, mock_dt, mock_copy2,
        mock_import, mock_wb, mock_read, mock_validate, mock_derive, mock_export
    ):
        """import_fills called with csv_path, template_path=workbook, inplace=True, account."""
        mock_dt.now.return_value.strftime.return_value = "20260304_090000"
        mock_wb.return_value.sheetnames = ["fills_clean"]
        mock_wb.return_value.__getitem__ = MagicMock(return_value=MagicMock())

        # Force CSV path — ensure SCHWAB_CLIENT_ID not seen
        with patch("scripts.run_daily_update.os.getenv", return_value=None):
            run_daily_update(_args(account="12345678"))

        mock_import.assert_called_once_with(
            Path("data/input/fills.csv"),
            template_path=Path("data/output/journal.xlsx"),
            output_path=Path("data/output/journal.xlsx"),
            inplace=True,
            account="12345678",
            source_tz="America/Los_Angeles",
        )

    @patch("scripts.run_daily_update.export_trades")
    @patch("scripts.run_daily_update.derive_trades", return_value=[])
    @patch("scripts.run_daily_update.validate_daily_flat")
    @patch("scripts.run_daily_update.read_fills", return_value=[])
    @patch("scripts.run_daily_update.load_workbook")
    @patch("scripts.run_daily_update.import_fills", return_value=(10, 3))
    @patch("scripts.run_daily_update.shutil.copy2")
    @patch("scripts.run_daily_update.datetime")
    @patch.object(Path, "mkdir")
    @patch.object(Path, "exists", return_value=True)
    def test_import_counts_printed(
        self, mock_exists, mock_mkdir, mock_dt, mock_copy2,
        mock_import, mock_wb, mock_read, mock_validate, mock_derive, mock_export
    ):
        """stdout includes 'Added 10 fills, skipped 3 duplicates'."""
        mock_dt.now.return_value.strftime.return_value = "20260304_090000"
        mock_wb.return_value.sheetnames = ["fills_clean"]
        mock_wb.return_value.__getitem__ = MagicMock(return_value=MagicMock())

        buf = io.StringIO()
        # Force CSV path — ensure SCHWAB_CLIENT_ID not seen
        with patch("scripts.run_daily_update.os.getenv", return_value=None), \
             redirect_stdout(buf):
            run_daily_update(_args())

        out = buf.getvalue()
        assert "Added 10 fills" in out
        assert "skipped 3 duplicates" in out


# ---------------------------------------------------------------------------
# TestDeriveStep
# ---------------------------------------------------------------------------


class TestDeriveStep(unittest.TestCase):
    @patch("scripts.run_daily_update.os.getenv", return_value=None)
    @patch("scripts.run_daily_update.export_trades")
    @patch("scripts.run_daily_update.compute_tags")
    @patch("scripts.run_daily_update.derive_trades")
    @patch("scripts.run_daily_update.validate_daily_flat")
    @patch("scripts.run_daily_update.read_fills")
    @patch("scripts.run_daily_update.load_workbook")
    @patch("scripts.run_daily_update.import_fills", return_value=(5, 0))
    @patch("scripts.run_daily_update.shutil.copy2")
    @patch("scripts.run_daily_update.datetime")
    @patch.object(Path, "mkdir")
    @patch.object(Path, "exists", return_value=True)
    def test_derive_step_call_order(
        self, mock_exists, mock_mkdir, mock_dt, mock_copy2,
        mock_import, mock_load_wb, mock_read, mock_validate, mock_derive, mock_tags, mock_export, mock_getenv
    ):
        """load_workbook → read_fills(stock_only=True) → validate → derive → compute_tags → export → save."""
        mock_dt.now.return_value.strftime.return_value = "20260304_090000"

        mock_ws = MagicMock()
        mock_wb_instance = MagicMock()
        mock_wb_instance.sheetnames = ["fills_clean"]
        mock_wb_instance.__getitem__ = MagicMock(return_value=mock_ws)
        mock_load_wb.return_value = mock_wb_instance

        fake_fills = [MagicMock(), MagicMock()]
        fake_trades = [MagicMock()]
        fake_tagged_trades = [MagicMock()]
        mock_read.return_value = fake_fills
        mock_derive.return_value = fake_trades
        mock_tags.return_value = fake_tagged_trades

        run_daily_update(_args(no_backup=True))

        # load_workbook called with workbook path
        mock_load_wb.assert_called_once_with(
            Path("data/output/journal.xlsx"), data_only=False
        )
        # read_fills called twice: once for stock fills, once for all fills (options tracking)
        from unittest.mock import call
        mock_read.assert_any_call(mock_ws, stock_only=True)
        mock_read.assert_any_call(mock_ws, stock_only=False)
        assert mock_read.call_count == 2
        # validate called with fills
        mock_validate.assert_called_once_with(fake_fills)
        # derive called with fills
        mock_derive.assert_called_once_with(fake_fills)
        # compute_tags called with derived trades
        mock_tags.assert_called_once_with(fake_trades, Path("artifacts/market_data"))
        # export called with tagged trades and workbook
        mock_export.assert_called_once_with(fake_tagged_trades, mock_wb_instance)
        # workbook saved
        mock_wb_instance.save.assert_called_once_with(Path("data/output/journal.xlsx"))

    @patch("scripts.run_daily_update.os.getenv", return_value=None)
    @patch("scripts.run_daily_update.export_trades")
    @patch("scripts.run_daily_update.compute_tags", return_value=[MagicMock()])
    @patch("scripts.run_daily_update.derive_trades", return_value=[MagicMock()])
    @patch("scripts.run_daily_update.validate_daily_flat")
    @patch("scripts.run_daily_update.read_fills", return_value=[MagicMock(), MagicMock()])
    @patch("scripts.run_daily_update.load_workbook")
    @patch("scripts.run_daily_update.import_fills", return_value=(2, 0))
    @patch.object(Path, "exists", return_value=True)
    def test_derive_step_stdout(
        self, mock_exists, mock_import, mock_load_wb,
        mock_read, mock_validate, mock_derive, mock_tags, mock_export, mock_getenv
    ):
        """stdout includes 'Derived 1 trades from 2 stock fills'."""
        mock_wb_instance = MagicMock()
        mock_wb_instance.sheetnames = ["fills_clean"]
        mock_wb_instance.__getitem__ = MagicMock(return_value=MagicMock())
        mock_load_wb.return_value = mock_wb_instance

        buf = io.StringIO()
        with redirect_stdout(buf):
            run_daily_update(_args(no_backup=True))

        out = buf.getvalue()
        assert "Derived 1 trades" in out
        assert "2 stock fills" in out


# ---------------------------------------------------------------------------
# TestFlatViolation
# ---------------------------------------------------------------------------


class TestFlatViolation(unittest.TestCase):
    @patch("scripts.run_daily_update.os.getenv", return_value=None)
    @patch("scripts.run_daily_update.export_trades")
    @patch("scripts.run_daily_update.derive_trades", return_value=[])
    @patch("scripts.run_daily_update.validate_daily_flat")  # warn-only; no exception
    @patch("scripts.run_daily_update.read_fills", return_value=[MagicMock()])
    @patch("scripts.run_daily_update.load_workbook")
    @patch("scripts.run_daily_update.import_fills", return_value=(1, 0))
    @patch.object(Path, "exists", return_value=True)
    def test_flat_violation_pipeline_continues(
        self, mock_exists, mock_import, mock_load_wb,
        mock_read, mock_validate, mock_derive, mock_export, mock_getenv
    ):
        """validate_daily_flat warns but does not raise — pipeline continues."""
        mock_wb_instance = MagicMock()
        mock_wb_instance.sheetnames = ["fills_clean"]
        mock_wb_instance.__getitem__ = MagicMock(return_value=MagicMock())
        mock_load_wb.return_value = mock_wb_instance

        # Must complete without SystemExit
        run_daily_update(_args(no_backup=True))
        mock_validate.assert_called_once()

    @patch("scripts.run_daily_update.os.getenv", return_value=None)
    @patch("scripts.run_daily_update.export_trades")
    @patch("scripts.run_daily_update.derive_trades", return_value=[])
    @patch("scripts.run_daily_update.validate_daily_flat")  # warn-only; no exception
    @patch("scripts.run_daily_update.read_fills", return_value=[MagicMock()])
    @patch("scripts.run_daily_update.load_workbook")
    @patch("scripts.run_daily_update.import_fills", return_value=(1, 0))
    @patch.object(Path, "exists", return_value=True)
    def test_flat_violation_derive_export_save_called(
        self, mock_exists, mock_import, mock_load_wb,
        mock_read, mock_validate, mock_derive, mock_export, mock_getenv
    ):
        """After flat warning, derive_trades/export_trades/wb.save ARE called."""
        mock_wb_instance = MagicMock()
        mock_wb_instance.sheetnames = ["fills_clean"]
        mock_wb_instance.__getitem__ = MagicMock(return_value=MagicMock())
        mock_load_wb.return_value = mock_wb_instance

        run_daily_update(_args(no_backup=True))

        mock_derive.assert_called_once()
        mock_export.assert_called_once()
        mock_wb_instance.save.assert_called_once()
