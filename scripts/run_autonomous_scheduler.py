#!/usr/bin/env python3
"""Autonomous scheduler entry point.

Finds the next pending phase from the backlog, then drives a full headless
phase cycle using ``run_phase.py``.

Safety invariants
-----------------
- **Kill switch wins**: if ``config/STOP_TRADING`` exists, exits immediately
  with code 1 — no phase is started.
- **No pending phase**: exits with code 0 (nothing to do).
- **run_phase.py failure**: propagates the non-zero exit code.

Usage (manual):
    python scripts/run_autonomous_scheduler.py

Usage (launchd — see config/launchd/com.raheem.agentos.autonomous_scheduler.plist.template):
    Install the plist with scripts/install_launchd.py and let launchd fire it
    on the configured schedule.

Flags:
    --dry-run          Print which phase would run without starting it.
    --status-file PATH Override path to context/project_status.md.
"""

from __future__ import annotations

import argparse
import datetime
import subprocess
import sys
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None  # type: ignore[assignment]

REPO = Path(__file__).parent.parent
KILL_SWITCH = REPO / "config" / "STOP_TRADING"


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.datetime.now().strftime("%H:%M:%S")
    line = f"[autonomous_scheduler] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)


def _check_kill_switch() -> None:
    """Abort immediately if the STOP_TRADING kill switch is active."""
    if KILL_SWITCH.exists():
        reason = ""
        try:
            reason = KILL_SWITCH.read_text().strip()
        except OSError:
            pass
        msg = "STOP_TRADING kill switch active — autonomous scheduler aborted."
        if reason:
            msg += f" Reason: {reason}"
        _log(msg, error=True)
        sys.exit(1)


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Autonomous scheduler: find next pending phase and run it headlessly.",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the next pending phase without launching run_phase.py.",
    )
    p.add_argument(
        "--status-file",
        metavar="PATH",
        default=None,
        help="Override path to context/project_status.md.",
    )
    return p.parse_args()


def main() -> None:
    # Load .env so ANTHROPIC_API_KEY is available for sub-processes
    if load_dotenv is not None:
        load_dotenv(REPO / ".env")

    # ── 1. Kill switch ───────────────────────────────────────────────────────
    _check_kill_switch()

    args = _parse_args()

    # ── 2. Backlog reader ────────────────────────────────────────────────────
    # Import after kill switch so we fail fast on kill switch, not import error
    sys.path.insert(0, str(REPO))
    from scripts.backlog_reader import get_next_pending_phase

    status_path = Path(args.status_file) if args.status_file else None
    result = get_next_pending_phase(status_path)

    if result is None:
        _log("No pending phases in backlog. Nothing to do.")
        sys.exit(0)

    phase_id, slug = result
    _log(f"Next pending phase = {phase_id} ({slug})")

    if args.dry_run:
        _log("--dry-run: skipping run_phase.py invocation.")
        sys.exit(0)

    # ── 3. Launch run_phase.py ───────────────────────────────────────────────
    venv_python = REPO / ".venv" / "bin" / "python"
    if not venv_python.exists():
        # Fall back to the Python running this script
        venv_python = Path(sys.executable)

    run_phase = REPO / "scripts" / "run_phase.py"
    cmd = [str(venv_python), str(run_phase), phase_id, slug, "--auto-pr"]

    _log(f"Launching: {' '.join(cmd)}")
    completed = subprocess.run(cmd, cwd=REPO)
    sys.exit(completed.returncode)


if __name__ == "__main__":
    main()
