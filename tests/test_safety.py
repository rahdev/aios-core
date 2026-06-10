"""Tests for aios.safety — kill switch and allowlist."""

from pathlib import Path

from aios.safety.kill_switch import activate, deactivate, is_kill_switch_active
from aios.safety.allowlist import Allowlist


class TestKillSwitch:
    def test_inactive_by_default(self, tmp_path):
        sentinel = tmp_path / "STOP"
        assert not is_kill_switch_active(sentinel)

    def test_activate_creates_file(self, tmp_path):
        sentinel = tmp_path / "STOP"
        activate(sentinel, "test reason")
        assert sentinel.exists()
        assert is_kill_switch_active(sentinel)

    def test_deactivate_removes_file(self, tmp_path):
        sentinel = tmp_path / "STOP"
        activate(sentinel)
        deactivated = deactivate(sentinel)
        assert deactivated
        assert not sentinel.exists()
        assert not is_kill_switch_active(sentinel)

    def test_deactivate_returns_false_when_not_active(self, tmp_path):
        sentinel = tmp_path / "STOP"
        assert not deactivate(sentinel)


class TestAllowlist:
    def test_empty_blocks_all(self):
        al: Allowlist[str] = Allowlist()
        assert not al.is_allowed("TSLA")
        assert not al.is_allowed("anything")

    def test_add_permits(self):
        al: Allowlist[str] = Allowlist()
        al.add("TSLA")
        assert al.is_allowed("TSLA")
        assert not al.is_allowed("AAPL")

    def test_clear_blocks_again(self):
        al: Allowlist[str] = Allowlist()
        al.add("TSLA")
        al.clear()
        assert not al.is_allowed("TSLA")

    def test_add_many(self):
        al: Allowlist[int] = Allowlist()
        al.add_many([1, 2, 3])
        assert al.is_allowed(1)
        assert not al.is_allowed(4)
