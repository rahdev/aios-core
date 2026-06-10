"""
Extract the Account Trade History section from a raw TOS account statement CSV.

The raw TOS export contains multiple sections (Cash Balance, Futures Statements,
Account Order History, Account Trade History, Profits and Losses, Account Summary).
This script extracts only the Account Trade History section and writes it as a
clean CSV matching the format expected by import_fills (same as tos_ytd.csv).

Section detection: Account Trade History rows all start with a leading comma
(empty first column). The section ends at the first blank line after the data.

Usage:
    python scripts/extract_trade_history.py --input data/input/raw_export.csv
    python scripts/extract_trade_history.py \\
        --input data/input/raw_export.csv \\
        --output data/input/tos_ytd.csv
"""

import argparse
import shutil
import sys
from datetime import datetime
from pathlib import Path

SECTION_HEADER = "Account Trade History"


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[extract_trade_history] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)


def extract_trade_history(input_path: Path, output_path: Path) -> int:
    """Extract Account Trade History rows from a raw TOS export CSV.

    Args:
        input_path: Path to the raw TOS account statement CSV.
        output_path: Path for the extracted output CSV.

    Returns:
        0 on success, 1 on error.
    """
    with input_path.open(encoding="utf-8-sig") as f:
        lines = f.readlines()

    # Find the section header line
    section_start = None
    for i, line in enumerate(lines):
        if line.strip() == SECTION_HEADER:
            section_start = i + 1  # column header is the next line
            break

    if section_start is None:
        _log(f"ERROR: Section '{SECTION_HEADER}' not found in {input_path}", error=True)
        return 1

    # Collect column header + data rows (all start with ',')
    # Stop at first blank line (section boundary)
    output_lines = []
    for line in lines[section_start:]:
        if not line.strip():
            break  # blank line = end of section
        if not line.startswith(","):
            break  # unexpected non-data line (safety)
        output_lines.append(line)

    if not output_lines:
        _log(f"ERROR: No data rows found under '{SECTION_HEADER}'.", error=True)
        return 1

    # Backup existing output file before overwriting
    if output_path.exists():
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_dir = output_path.parent / "backups"
        backup_path = backup_dir / f"{output_path.stem}_{timestamp}{output_path.suffix}"
        try:
            backup_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(output_path, backup_path)
            _log(f"Backup — {backup_path}")
        except OSError as exc:
            _log(f"ERROR: Backup failed: {exc}", error=True)
            return 1

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="") as f:
        f.writelines(output_lines)

    data_rows = len(output_lines) - 1  # subtract header row
    _log(f"Extracted {data_rows} fill rows → {output_path}")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Extract Account Trade History section from a raw TOS account statement CSV."
        ),
    )
    parser.add_argument(
        "--input",
        type=Path,
        required=True,
        help="Path to the raw TOS account statement CSV export.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/input/tos_ytd.csv"),
        help="Output path (default: data/input/tos_ytd.csv).",
    )
    return parser


def main() -> None:
    args = _build_parser().parse_args()
    if not args.input.exists():
        _log(f"ERROR: Input file not found: {args.input}", error=True)
        sys.exit(1)
    sys.exit(extract_trade_history(args.input, args.output))


if __name__ == "__main__":
    main()
