"""
CLI utilities shared across domain entrypoints.

Provides: argument parsing helpers, standard exit codes, colored output.
"""

import argparse
import sys
from pathlib import Path


EXIT_OK = 0
EXIT_ERROR = 1
EXIT_KILLED = 2


def make_parser(description: str, **kwargs: object) -> argparse.ArgumentParser:
    """Return an ArgumentParser with common flags pre-added."""
    parser = argparse.ArgumentParser(description=description, **kwargs)
    parser.add_argument("--dry-run", action="store_true", help="Run without writing output")
    parser.add_argument("--date", default=None, help="Target date YYYY-MM-DD (defaults to today)")
    return parser


def require_path(value: str, flag: str = "--path") -> Path:
    """Parse and validate a Path argument; exit with error if missing."""
    p = Path(value)
    if not p.exists():
        print(f"Error: {flag} path does not exist: {p}", file=sys.stderr)
        sys.exit(EXIT_ERROR)
    return p


def log(msg: str, error: bool = False) -> None:
    """Timestamped single-line log to stdout/stderr."""
    from aios.utils.dates import utc_now
    ts = utc_now().strftime("%H:%M:%S")
    stream = sys.stderr if error else sys.stdout
    print(f"[{ts}] {msg}", file=stream, flush=True)
