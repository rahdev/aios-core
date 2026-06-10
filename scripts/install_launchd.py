#!/usr/bin/env python3
"""Install launchd jobs for core-agent-os automation.

Usage:
    python scripts/install_launchd.py

Installs:
    - com.raheem.agentos.daily_update  (weekdays 17:30 PST)
    - com.raheem.agentos.morning_report (weekdays 06:15 PST)
"""
import subprocess
import sys
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).parent.parent
VENV_PYTHON = sys.executable
LAUNCHD_DIR = Path.home() / "Library/LaunchAgents"


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[install_launchd] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)

PLISTS = [
    "com.raheem.agentos.daily_update",
    "com.raheem.agentos.morning_report",
]


def install(label: str) -> None:
    template_path = REPO / f"config/launchd/{label}.plist.template"
    if not template_path.exists():
        raise FileNotFoundError(f"Template not found: {template_path}")

    template = template_path.read_text()
    resolved = (
        template
        .replace("__VENV_PYTHON__", str(VENV_PYTHON))
        .replace("__REPO_ROOT__", str(REPO))
    )

    dest = LAUNCHD_DIR / f"{label}.plist"
    dest.write_text(resolved)
    _log(f"Wrote: {dest}")

    # Unload first (ignore errors if not loaded)
    subprocess.run(["launchctl", "unload", str(dest)], capture_output=True)

    # Load the job
    subprocess.run(["launchctl", "load", str(dest)], check=True)
    _log(f"Installed: {label}")


if __name__ == "__main__":
    LAUNCHD_DIR.mkdir(parents=True, exist_ok=True)
    for label in PLISTS:
        install(label)
    _log("Done. Jobs will run on schedule.")
    _log("Verify: launchctl list | grep agentos")
