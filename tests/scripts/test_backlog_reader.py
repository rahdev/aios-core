"""Tests for scripts/backlog_reader.py."""

import textwrap
from pathlib import Path

import pytest

from scripts.backlog_reader import _slugify, get_next_pending_phase


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _write_status(tmp_path: Path, content: str) -> Path:
    p = tmp_path / "project_status.md"
    p.write_text(textwrap.dedent(content))
    return p


# ---------------------------------------------------------------------------
# _slugify
# ---------------------------------------------------------------------------


class TestSlugify:
    def test_basic(self):
        assert _slugify("Intraday Fills Daemon") == "intraday-fills-daemon"

    def test_numbers(self):
        assert _slugify("MCP Server for Journal Workbook") == "mcp-server-for-journal-workbook"

    def test_trailing_status_stripped(self):
        assert _slugify("Daily Analysis (COMPLETE)") == "daily-analysis"

    def test_special_chars_collapsed(self):
        assert _slugify("A/B & C--D") == "a-b-c-d"

    def test_leading_trailing_dashes_stripped(self):
        assert _slugify("  Hello World  ") == "hello-world"


# ---------------------------------------------------------------------------
# get_next_pending_phase
# ---------------------------------------------------------------------------


def _backlog(*entries: str) -> str:
    """Wrap entries in a ## Backlog section."""
    return "## Backlog (sequenced)\n\n" + "\n".join(entries) + "\n"


class TestGetNextPendingPhase:
    def test_returns_first_pending(self, tmp_path):
        status = _write_status(
            tmp_path,
            _backlog(
                "1. ~~**A1 — Raw Ingestion**~~ — ✅ COMPLETE",
                "2. ~~**A2 — Canonical Fill Mapping**~~ — ✅ COMPLETE",
                "3. **A9 — Intraday Fills Daemon** ← next up",
                "4. **A10 — MCP Server for Journal Workbook**",
            ),
        )
        result = get_next_pending_phase(status)
        assert result == ("A9", "intraday-fills-daemon")

    def test_skips_in_progress(self, tmp_path):
        status = _write_status(
            tmp_path,
            _backlog(
                "- **WF17 — Real-Time Setup Alerting** (IN PROGRESS)",
                "- **A9 — Intraday Fills Daemon** ← next up",
            ),
        )
        result = get_next_pending_phase(status)
        assert result == ("A9", "intraday-fills-daemon")

    def test_skips_complete(self, tmp_path):
        status = _write_status(
            tmp_path,
            _backlog(
                "- ~~**WF1 — Scaffold**~~ — ✅ COMPLETE",
                "- ~~**WF2 — PR Automation**~~ — ✅ COMPLETE",
                "- **A9 — Intraday Fills Daemon** ← next up",
            ),
        )
        result = get_next_pending_phase(status)
        assert result == ("A9", "intraday-fills-daemon")

    def test_returns_none_when_all_complete(self, tmp_path):
        status = _write_status(
            tmp_path,
            _backlog(
                "- ~~**WF1 — Scaffold**~~ — ✅ COMPLETE",
                "- ~~**WF2 — PR Automation**~~ — ✅ COMPLETE",
            ),
        )
        result = get_next_pending_phase(status)
        assert result is None

    def test_returns_none_when_empty(self, tmp_path):
        status = _write_status(tmp_path, "# Project Status\n\nNo phases yet.\n")
        result = get_next_pending_phase(status)
        assert result is None

    def test_raises_on_missing_file(self, tmp_path):
        missing = tmp_path / "missing.md"
        with pytest.raises(FileNotFoundError):
            get_next_pending_phase(missing)

    def test_hyphen_separator_supported(self, tmp_path):
        status = _write_status(
            tmp_path,
            _backlog("- **A11 - Journal SQLite Migration**"),
        )
        result = get_next_pending_phase(status)
        assert result == ("A11", "journal-sqlite-migration")

    def test_mixed_ids(self, tmp_path):
        """WF and A prefixed IDs are both parsed correctly."""
        status = _write_status(
            tmp_path,
            _backlog(
                "- ~~**WF21 — API Key Auth**~~ — ✅ COMPLETE",
                "- **A9 — Intraday Fills Daemon**",
            ),
        )
        result = get_next_pending_phase(status)
        assert result == ("A9", "intraday-fills-daemon")

    def test_slug_with_ampersand_and_slash(self, tmp_path):
        status = _write_status(
            tmp_path,
            _backlog("- **A6 — Tagging & Rule Compliance**"),
        )
        result = get_next_pending_phase(status)
        assert result is not None
        phase_id, slug = result
        assert phase_id == "A6"
        assert "tagging" in slug
        assert "rule" in slug
        assert "compliance" in slug
