"""Kill switch implementation for emergency shutdown."""

from pathlib import Path


DEFAULT_KILL_SWITCH_PATH = Path("./config/STOP_TRADING")


def is_kill_switch_active(path: Path | None = None) -> bool:
    """
    Check if kill switch is active.

    Kill switch is active if the file exists (content doesn't matter).
    This is a fail-safe: if file exists, we stop.

    Args:
        path: Path to kill switch file. Defaults to ./config/STOP_TRADING

    Returns:
        True if kill switch is active (file exists), False otherwise
    """
    kill_path = path or DEFAULT_KILL_SWITCH_PATH
    return kill_path.exists()


def activate_kill_switch(path: Path | None = None, reason: str = "") -> None:
    """
    Activate the kill switch by creating the file.

    Args:
        path: Path to kill switch file
        reason: Optional reason for activation (written to file)
    """
    kill_path = path or DEFAULT_KILL_SWITCH_PATH
    kill_path.parent.mkdir(parents=True, exist_ok=True)
    kill_path.write_text(reason or "Kill switch activated")


def deactivate_kill_switch(path: Path | None = None) -> bool:
    """
    Deactivate the kill switch by removing the file.

    Args:
        path: Path to kill switch file

    Returns:
        True if file was removed, False if it didn't exist
    """
    kill_path = path or DEFAULT_KILL_SWITCH_PATH
    if kill_path.exists():
        kill_path.unlink()
        return True
    return False
