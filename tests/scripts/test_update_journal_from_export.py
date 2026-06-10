"""
Unit tests for scripts/update_journal_from_export.py (Phase WF4).

Tests cover wrapper-specific behaviors only — extract_trade_history and
run_daily_update are each tested independently in their own test files.

  - Missing --raw file → exit 1
  - extract_trade_history returns 1 → exit 1; run_daily_update not called
  - Successful pipeline → raw export file deleted
  - Raw file deletion fails (OSError) → warning printed; exits 0 (no error)
"""

import io
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.update_journal_from_export import main


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _run_main(raw_path: Path, extra_argv: list = None):
    """Invoke main() with --raw pointing at raw_path."""
    argv = ["update_journal_from_export.py", "--raw", str(raw_path)]
    if extra_argv:
        argv += extra_argv
    with patch("sys.argv", argv):
        main()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_missing_raw_exits_1(tmp_path):
    """--raw points to a nonexistent file → exit 1."""
    nonexistent = tmp_path / "raw_export.csv"  # not created

    with pytest.raises(SystemExit) as exc_info:
        _run_main(nonexistent)

    assert exc_info.value.code == 1


@patch("scripts.update_journal_from_export.run_daily_update")
@patch("scripts.update_journal_from_export.extract_trade_history", return_value=1)
def test_extract_fails_exits_without_update(mock_extract, mock_update, tmp_path):
    """extract_trade_history returns 1 → exit 1; run_daily_update never called."""
    raw = tmp_path / "raw_export.csv"
    raw.write_text("content\n")

    with pytest.raises(SystemExit) as exc_info:
        _run_main(raw)

    assert exc_info.value.code == 1
    mock_update.assert_not_called()


@patch("scripts.update_journal_from_export.run_daily_update")
@patch("scripts.update_journal_from_export.extract_trade_history", return_value=0)
def test_raw_deleted_after_success(mock_extract, mock_update, tmp_path):
    """Successful pipeline → raw export file is deleted."""
    raw = tmp_path / "raw_export.csv"
    raw.write_text("content\n")

    _run_main(raw)

    assert not raw.exists()


@patch("scripts.update_journal_from_export.run_daily_update")
@patch("scripts.update_journal_from_export.extract_trade_history", return_value=0)
def test_delete_failure_warns_not_exit(mock_extract, mock_update, tmp_path):
    """Delete fails (OSError) → warning printed to stderr; exits 0."""
    raw = tmp_path / "raw_export.csv"
    raw.write_text("content\n")

    buf = io.StringIO()
    with patch.object(Path, "unlink", side_effect=OSError("permission denied")):
        with redirect_stderr(buf):
            _run_main(raw)  # must not raise SystemExit

    assert "WARNING" in buf.getvalue()
