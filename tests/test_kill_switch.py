"""Tests for kill switch functionality."""

import pytest
from pathlib import Path
import tempfile

from core_os.safety.kill_switch import (
    is_kill_switch_active,
    activate_kill_switch,
    deactivate_kill_switch,
)


@pytest.fixture
def temp_kill_switch():
    """Create a temporary kill switch path for testing."""
    with tempfile.TemporaryDirectory() as tmpdir:
        yield Path(tmpdir) / "STOP_TRADING"


class TestKillSwitch:
    """Tests for kill switch operations."""

    def test_inactive_by_default(self, temp_kill_switch):
        """Kill switch is inactive when file doesn't exist."""
        assert is_kill_switch_active(temp_kill_switch) is False

    def test_activate_creates_file(self, temp_kill_switch):
        """Activating kill switch creates the file."""
        assert not temp_kill_switch.exists()
        activate_kill_switch(temp_kill_switch, "Test activation")
        assert temp_kill_switch.exists()
        assert is_kill_switch_active(temp_kill_switch) is True

    def test_activate_with_reason(self, temp_kill_switch):
        """Activation reason is written to file."""
        reason = "Emergency stop requested"
        activate_kill_switch(temp_kill_switch, reason)
        content = temp_kill_switch.read_text()
        assert content == reason

    def test_deactivate_removes_file(self, temp_kill_switch):
        """Deactivating kill switch removes the file."""
        activate_kill_switch(temp_kill_switch)
        assert is_kill_switch_active(temp_kill_switch) is True

        result = deactivate_kill_switch(temp_kill_switch)
        assert result is True
        assert is_kill_switch_active(temp_kill_switch) is False
        assert not temp_kill_switch.exists()

    def test_deactivate_nonexistent_returns_false(self, temp_kill_switch):
        """Deactivating nonexistent kill switch returns False."""
        result = deactivate_kill_switch(temp_kill_switch)
        assert result is False

    def test_file_existence_is_trigger(self, temp_kill_switch):
        """Empty file still triggers kill switch."""
        temp_kill_switch.parent.mkdir(parents=True, exist_ok=True)
        temp_kill_switch.touch()  # Create empty file
        assert is_kill_switch_active(temp_kill_switch) is True

    def test_creates_parent_directories(self):
        """Activation creates parent directories if needed."""
        with tempfile.TemporaryDirectory() as tmpdir:
            deep_path = Path(tmpdir) / "a" / "b" / "c" / "STOP"
            activate_kill_switch(deep_path)
            assert deep_path.exists()
