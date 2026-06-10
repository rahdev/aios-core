"""
Unit tests for scripts/extract_trade_history.py (Phase WF4).

Tests cover:
  - Section not found in raw file → returns 1, error to stderr
  - Section found but no data rows → returns 1
  - Successful extraction → returns 0; output has header + data rows
  - Existing output file → backup created in output_parent/backups/ before overwrite
  - Backup failure (OSError) → returns 1
  - Blank line terminates section → rows after blank line not included
  - Output first line is column header (section title excluded)

All tests use real temp files via tmp_path — no mocking needed.
"""

import io
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.extract_trade_history import extract_trade_history

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_COLUMN_HEADER = ",Exec Time,Spread,Side,Qty,Pos Effect,Symbol,Exp,Strike,Type,Price,Net Price,Order Type\n"
_DATA_ROW_1    = ",3/3/26 07:14:29,STOCK,BUY,+100,,TSLA,,,,150.00,150.00,MARKET\n"
_DATA_ROW_2    = ",3/3/26 08:00:00,STOCK,SELL,-100,,TSLA,,,,155.00,155.00,LIMIT\n"


def _make_raw(tmp_path: Path, *, include_section: bool = True, data_lines: list = None) -> Path:
    """Write a minimal TOS account statement CSV to a temp file.

    Args:
        include_section: If False, omits the Account Trade History section header.
        data_lines: Lines to write after the column header (default: 2 data rows).
    """
    if data_lines is None:
        data_lines = [_DATA_ROW_1, _DATA_ROW_2]

    raw = tmp_path / "raw_export.csv"
    lines = ["Account Statement\n", "\n"]
    if include_section:
        lines += [
            "Account Trade History\n",
            _COLUMN_HEADER,
        ] + data_lines + [
            "\n",                          # blank line ends section
            "Profits and Losses\n",
        ]
    else:
        lines += ["Some Other Section\n", "data\n"]

    raw.write_text("".join(lines), encoding="utf-8")
    return raw


# ---------------------------------------------------------------------------
# Tests: error cases
# ---------------------------------------------------------------------------


def test_section_not_found(tmp_path):
    """No Account Trade History header → returns 1 and prints error to stderr."""
    raw = _make_raw(tmp_path, include_section=False)
    out = tmp_path / "tos_ytd.csv"

    buf = io.StringIO()
    with redirect_stderr(buf):
        rc = extract_trade_history(raw, out)

    assert rc == 1
    assert "Account Trade History" in buf.getvalue()
    assert not out.exists()


def test_no_data_rows(tmp_path):
    """Section header found but no data rows → returns 0; output has header only (0 fills)."""
    raw = _make_raw(tmp_path, data_lines=[])
    out = tmp_path / "tos_ytd.csv"

    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = extract_trade_history(raw, out)

    assert rc == 0
    assert out.exists()
    lines = out.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1          # column header only, no data rows
    assert "Extracted 0 fill rows" in buf.getvalue()


# ---------------------------------------------------------------------------
# Tests: successful extraction
# ---------------------------------------------------------------------------


def test_successful_extraction(tmp_path):
    """Valid section → returns 0; output contains column header + 2 data rows."""
    raw = _make_raw(tmp_path)
    out = tmp_path / "tos_ytd.csv"

    rc = extract_trade_history(raw, out)

    assert rc == 0
    assert out.exists()
    lines = out.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3          # column header + 2 data rows
    assert lines[0] == _COLUMN_HEADER.rstrip("\n")


def test_output_excludes_section_header(tmp_path):
    """Output first line is the column header (starts with ','), not 'Account Trade History'."""
    raw = _make_raw(tmp_path)
    out = tmp_path / "tos_ytd.csv"

    extract_trade_history(raw, out)

    first_line = out.read_text(encoding="utf-8").splitlines()[0]
    assert first_line.startswith(",")
    assert "Account Trade History" not in first_line


def test_stops_at_blank_line(tmp_path):
    """Data rows after the first blank line are not included in output."""
    extra_row = ",1/2/26 09:00:00,STOCK,BUY,+50,,AAPL,,,,100.00,100.00,MARKET\n"
    # Insert an extra row AFTER the blank line (simulate a second section bleeding in)
    raw = tmp_path / "raw_export.csv"
    raw.write_text(
        "Account Statement\n"
        "\n"
        "Account Trade History\n"
        + _COLUMN_HEADER
        + _DATA_ROW_1
        + "\n"               # blank line ends section
        + extra_row,         # should NOT be included
        encoding="utf-8",
    )
    out = tmp_path / "tos_ytd.csv"

    rc = extract_trade_history(raw, out)

    assert rc == 0
    lines = out.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2          # column header + 1 data row only
    assert "AAPL" not in out.read_text()


# ---------------------------------------------------------------------------
# Tests: backup behaviour
# ---------------------------------------------------------------------------


def test_backup_created_when_output_exists(tmp_path):
    """Pre-existing output file is backed up to output_parent/backups/ before overwrite."""
    raw = _make_raw(tmp_path)
    out = tmp_path / "tos_ytd.csv"
    out.write_text("old content\n", encoding="utf-8")

    rc = extract_trade_history(raw, out)

    assert rc == 0
    backup_dir = tmp_path / "backups"
    assert backup_dir.exists()
    backups = list(backup_dir.glob("tos_ytd_*.csv"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "old content\n"


def test_backup_failure_returns_1(tmp_path):
    """If backup fails (OSError), returns 1 and does not overwrite output."""
    raw = _make_raw(tmp_path)
    out = tmp_path / "tos_ytd.csv"
    out.write_text("original content\n", encoding="utf-8")

    with patch("scripts.extract_trade_history.shutil.copy2", side_effect=OSError("disk full")):
        rc = extract_trade_history(raw, out)

    assert rc == 1
    # Original file must be untouched
    assert out.read_text(encoding="utf-8") == "original content\n"
