"""
File-sentinel kill switch — domain-agnostic emergency stop.

Usage:
    from aios.safety.kill_switch import is_kill_switch_active

    if is_kill_switch_active():
        sys.exit(1)

The kill switch is active when the sentinel file exists.
Content is irrelevant — existence is the signal (fail-safe pattern).
Domains choose their own sentinel path (e.g. config/STOP_TRADING,
config/STOP_PROCESSING, config/STOP_ALL).
"""

from pathlib import Path


DEFAULT_SENTINEL_PATH = Path("./config/STOP")


def is_kill_switch_active(path: Path | None = None) -> bool:
    """Return True if the sentinel file exists."""
    return (path or DEFAULT_SENTINEL_PATH).exists()


def activate(path: Path | None = None, reason: str = "") -> None:
    """Create sentinel file to activate kill switch."""
    p = path or DEFAULT_SENTINEL_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(reason or "Kill switch activated")


def deactivate(path: Path | None = None) -> bool:
    """Remove sentinel file; return True if it existed."""
    p = path or DEFAULT_SENTINEL_PATH
    if p.exists():
        p.unlink()
        return True
    return False
