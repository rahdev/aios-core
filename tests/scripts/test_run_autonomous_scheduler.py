"""Tests for scripts/run_autonomous_scheduler.py."""

import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

REPO = Path(__file__).parent.parent.parent
SCHEDULER = REPO / "scripts" / "run_autonomous_scheduler.py"


def _run(args: list[str], env: dict | None = None) -> subprocess.CompletedProcess:
    """Run the scheduler script as a subprocess."""
    import os

    proc_env = os.environ.copy()
    if env:
        proc_env.update(env)
    return subprocess.run(
        [sys.executable, str(SCHEDULER)] + args,
        capture_output=True,
        text=True,
        env=proc_env,
        cwd=str(REPO),
    )


# ---------------------------------------------------------------------------
# Kill switch
# ---------------------------------------------------------------------------


class TestKillSwitch:
    def test_aborts_when_kill_switch_active(self, tmp_path, monkeypatch):
        """Scheduler exits 1 immediately when STOP_TRADING exists."""
        kill = tmp_path / "STOP_TRADING"
        kill.write_text("test stop")

        # Patch KILL_SWITCH inside the module
        import scripts.run_autonomous_scheduler as mod

        monkeypatch.setattr(mod, "KILL_SWITCH", kill)

        with pytest.raises(SystemExit) as exc_info:
            mod._check_kill_switch()

        assert exc_info.value.code == 1

    def test_passes_when_kill_switch_absent(self, tmp_path, monkeypatch):
        """Scheduler does not abort when STOP_TRADING is absent."""
        kill = tmp_path / "STOP_TRADING"
        # Do not create the file

        import scripts.run_autonomous_scheduler as mod

        monkeypatch.setattr(mod, "KILL_SWITCH", kill)

        # Should return without raising
        mod._check_kill_switch()

    def test_kill_switch_reason_printed(self, tmp_path, monkeypatch, capsys):
        kill = tmp_path / "STOP_TRADING"
        kill.write_text("Emergency stop by operator")

        import scripts.run_autonomous_scheduler as mod

        monkeypatch.setattr(mod, "KILL_SWITCH", kill)

        with pytest.raises(SystemExit):
            mod._check_kill_switch()

        captured = capsys.readouterr()
        assert "Emergency stop by operator" in captured.err


# ---------------------------------------------------------------------------
# Dry-run / backlog integration
# ---------------------------------------------------------------------------


class TestDryRun:
    def test_dry_run_no_pending(self, tmp_path, monkeypatch):
        """Dry-run exits 0 with informative message when backlog is empty."""
        status = tmp_path / "project_status.md"
        status.write_text("## Backlog (sequenced)\n\n- ~~**WF1 — Scaffold**~~ — ✅ COMPLETE\n")

        kill = tmp_path / "STOP_TRADING"  # does not exist

        import scripts.run_autonomous_scheduler as mod
        import scripts.backlog_reader as br

        monkeypatch.setattr(mod, "KILL_SWITCH", kill)
        monkeypatch.setattr(br, "STATUS_FILE", status)

        with pytest.raises(SystemExit) as exc_info:
            with patch("sys.argv", ["run_autonomous_scheduler.py", "--dry-run", "--status-file", str(status)]):
                mod.main()

        assert exc_info.value.code == 0

    def test_dry_run_with_pending(self, tmp_path, monkeypatch, capsys):
        """Dry-run prints the pending phase and exits 0 without running run_phase.py."""
        status = tmp_path / "project_status.md"
        status.write_text(
            "## Backlog (sequenced)\n\n"
            "- ~~**WF1 — Scaffold**~~ — ✅ COMPLETE\n"
            "- **A9 — Intraday Fills Daemon** ← next up\n"
        )

        kill = tmp_path / "STOP_TRADING"  # does not exist

        import scripts.run_autonomous_scheduler as mod
        import scripts.backlog_reader as br

        monkeypatch.setattr(mod, "KILL_SWITCH", kill)
        monkeypatch.setattr(br, "STATUS_FILE", status)

        with patch("sys.argv", ["run_autonomous_scheduler.py", "--dry-run", "--status-file", str(status)]):
            with patch("subprocess.run") as mock_run:
                with pytest.raises(SystemExit) as exc_info:
                    mod.main()

        # subprocess.run (run_phase.py) must NOT have been called
        mock_run.assert_not_called()
        assert exc_info.value.code == 0
        captured = capsys.readouterr()
        assert "A9" in captured.out
