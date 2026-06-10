#!/usr/bin/env python3
"""Backlog reader for the autonomous scheduler.

Parses `context/project_status.md` and returns the next pending phase —
one whose heading exists but carries no status suffix (neither COMPLETE
nor IN PROGRESS).

Usage (CLI):
    python scripts/backlog_reader.py            # prints phase_id slug
    python scripts/backlog_reader.py --json     # prints {"phase_id": ..., "slug": ...}

Library:
    from scripts.backlog_reader import get_next_pending_phase
    result = get_next_pending_phase()  # (phase_id, slug) or None
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).parent.parent
STATUS_FILE = REPO / "context" / "project_status.md"


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[backlog_reader] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)

# Matches:  ## Phase WF7 – Daily Analysis Command (COMPLETE)
#           ## Phase A9 – Intraday Fills Daemon
_HEADING_RE = re.compile(
    r"^## Phase\s+(?P<id>[A-Z]+[\w.-]+)\s+[–\-]\s+(?P<title>.+?)(?:\s+\((?P<status>[^)]+)\))?\s*$"
)

# Matches backlog list entries (both hyphen and numbered):
#   - **A9 — Intraday Fills Daemon** ← next up
#   5. **A9 — Intraday Fills Daemon** ← next up
#   - ~~**A8 — SQLite Bar Migration**~~ — ✅ COMPLETE
_BACKLOG_RE = re.compile(
    r"^(?:-|\d+\.)\s+(?P<struck>~~)?\*\*(?P<id>(?:WF|A)\d+)\s*[—\-]\s*(?P<title>[^*]+?)\*\*"
)


def _slugify(title: str) -> str:
    """Convert a phase title to a URL-safe slug.

    Example: "Intraday Fills Daemon" → "intraday-fills-daemon"
    """
    # Strip trailing parenthetical status if any leaked through
    title = re.sub(r"\s*\([^)]+\)\s*$", "", title).strip()
    slug = title.lower()
    slug = re.sub(r"[^a-z0-9]+", "-", slug)
    slug = slug.strip("-")
    return slug


def get_next_pending_phase(
    status_file: Path | None = None,
) -> tuple[str, str] | None:
    """Return (phase_id, slug) of the next pending phase, or None.

    A phase is *pending* when its heading has no status suffix anywhere in
    the line — neither ``(COMPLETE)`` nor ``(IN PROGRESS)``. Only headings
    in the Backlog section are considered; phase history above it is skipped.
    """
    path = status_file or STATUS_FILE
    if not path.exists():
        raise FileNotFoundError(f"Status file not found: {path}")

    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()

    # Find the backlog section — only scan from there onwards
    backlog_start = None
    for i, line in enumerate(lines):
        if line.startswith("## Backlog"):
            backlog_start = i
            break

    # If no backlog section found, fall back to full scan
    scan_lines = lines[backlog_start:] if backlog_start is not None else lines

    for line in scan_lines:
        # Try backlog list entry first (preferred — backlog is the source of truth)
        m = _BACKLOG_RE.match(line)
        if m:
            if m.group("struck"):
                continue  # struck-through = complete
            line_upper = line.upper()
            if "COMPLETE" in line_upper or "IN PROGRESS" in line_upper:
                continue
            phase_id = m.group("id")
            title = m.group("title").strip()
            slug = _slugify(title)
            return phase_id, slug

    return None


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Return the next pending phase from context/project_status.md."
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output as JSON object instead of 'PHASE_ID slug'",
    )
    parser.add_argument(
        "--status-file",
        metavar="PATH",
        default=None,
        help="Override path to project_status.md",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    status_path = Path(args.status_file) if args.status_file else None
    result = get_next_pending_phase(status_path)

    if result is None:
        _log("No pending phases found.", error=True)
        sys.exit(0)

    phase_id, slug = result
    if args.json:
        print(json.dumps({"phase_id": phase_id, "slug": slug}))
    else:
        print(f"{phase_id} {slug}")
