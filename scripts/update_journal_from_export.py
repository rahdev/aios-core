"""
Update journal from raw TOS export (Phase WF4).

Runs both steps in order from a single command:

    [1/2] Extract  — extract Account Trade History from raw TOS export
                     → backs up existing tos_ytd.csv, writes new one
    [2/2] Update   — backup workbook, import fills, derive trades

Usage:
    python scripts/update_journal_from_export.py --raw data/input/raw_export.csv
    python scripts/update_journal_from_export.py \\
        --raw data/input/raw_export.csv \\
        --workbook data/output/journal.xlsx
"""

import argparse
import sys
from datetime import datetime
from pathlib import Path


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[update_journal_from_export] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)

# Ensure project root is on sys.path when this file is run directly as a script.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from scripts.extract_trade_history import extract_trade_history
from scripts.run_daily_update import run_daily_update


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Update journal from raw TOS export: extract Account Trade History, "
            "then backup → import → derive (Phase WF4)."
        ),
    )
    parser.add_argument(
        "--raw",
        type=Path,
        required=True,
        help="Path to the raw TOS account statement CSV export.",
    )
    parser.add_argument(
        "--csv",
        type=Path,
        default=Path("data/input/tos_ytd.csv"),
        help="Path for the extracted trade history CSV (default: data/input/tos_ytd.csv).",
    )
    parser.add_argument(
        "--workbook",
        type=Path,
        default=Path("data/output/journal.xlsx"),
        help="Path to the Excel journal workbook (default: data/output/journal.xlsx).",
    )
    parser.add_argument(
        "--account",
        default="TOS_PRIMARY",
        help="Account ID for canonical mapping (default: TOS_PRIMARY).",
    )
    parser.add_argument(
        "--no-backup",
        action="store_true",
        default=False,
        help="Skip workbook backup in the update step.",
    )
    parser.add_argument(
        "--backup-dir",
        type=Path,
        default=Path("data/output/backups"),
        help="Directory for workbook backups (default: data/output/backups/).",
    )
    parser.add_argument(
        "--source-tz",
        dest="source_tz",
        default="America/Los_Angeles",
        help="IANA timezone of Exec Time in the TOS CSV export (default: America/Los_Angeles).",
    )
    return parser


def main() -> None:
    args = _build_parser().parse_args()

    if not args.raw.exists():
        _log(f"ERROR: Raw export file not found: {args.raw}", error=True)
        sys.exit(1)

    # [1/2] Extract Account Trade History → tos_ytd.csv
    _log(f"[1/2] Extract — {args.raw} → {args.csv}")
    rc = extract_trade_history(args.raw, args.csv)
    if rc != 0:
        sys.exit(rc)

    # [2/2] Run daily update (backup → import → derive)
    _log(f"[2/2] Update — {args.csv} → {args.workbook}")
    update_args = argparse.Namespace(
        csv_path=args.csv,
        workbook=args.workbook,
        account=args.account,
        no_backup=args.no_backup,
        backup_dir=args.backup_dir,
        source_tz=args.source_tz,
    )
    run_daily_update(update_args)

    # Clean up raw export — sensitive data, no longer needed after successful import
    try:
        args.raw.unlink()
        _log(f"Deleted raw export: {args.raw}")
    except OSError as exc:
        _log(f"WARNING: Could not delete raw export: {exc}", error=True)


if __name__ == "__main__":
    main()
