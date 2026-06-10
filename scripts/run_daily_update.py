"""
CLI entrypoint for daily journal update (Phase WF4 / A5).

Runs the 3-step daily ops pipeline in order:

    [1/3] Backup   — copy workbook to backups/<stem>_YYYYMMDD_HHMMSS.xlsx
    [2/3] Import   — idempotent fill import (Schwab API if creds present, else TOS CSV)
    [3/3] Derive   — STOCK-only FIFO trade derivation with daily flat gate

Import path selection (automatic):
    If SCHWAB_CLIENT_ID is set in the environment, fills are fetched from the
    Schwab API via schwab_fetch_fills.py.  If SCHWAB_CLIENT_ID is absent,
    falls back to TOS CSV import (--csv required in that case).

Options limitation (by design):
    Option fills are imported and stored in fills_clean but are NOT processed
    by the FIFO engine.  validate_daily_flat runs on stock fills only.

Usage (Schwab API path — default when creds configured):
    python scripts/run_daily_update.py

Usage (CSV fallback):
    python scripts/run_daily_update.py --csv data/input/tos_ytd.csv
    python scripts/run_daily_update.py --csv data/input/tos_ytd.csv --workbook data/output/journal.xlsx --no-backup
"""

import argparse
import logging
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

# Ensure project root is on sys.path when this file is run directly as a script.
# (Python adds the script's directory to sys.path[0], not the project root.)
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from dotenv import load_dotenv

load_dotenv()

from openpyxl import load_workbook

from adapters.broker.tos.fill_reader import FILLS_SHEET_NAME, read_fills
from adapters.broker.tos.import_to_excel import import_fills
from adapters.broker.tos.trade_export import export_trades, export_trades_to_db
from domain.trading.journal.fifo_engine import derive_trades
from domain.trading.journal.tag_engine import compute_tags
from scripts.journal_derive_trades import validate_daily_flat

logger = logging.getLogger(__name__)


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[run_daily_update] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------


def run_daily_update(args: argparse.Namespace) -> None:
    """Run the 3-step daily ops pipeline.

    Steps execute in order; any failure exits non-zero immediately.
    No downstream steps execute after a failure.

    Args:
        args: Parsed argparse namespace with attributes:
            csv_path, workbook, account, no_backup, backup_dir.

    Raises:
        SystemExit: On any step failure (exit code 1).
    """
    csv_path: Path = args.csv_path
    workbook: Path = args.workbook
    account: str = args.account
    no_backup: bool = args.no_backup
    backup_dir: Path = args.backup_dir
    use_schwab: bool = bool(os.getenv("SCHWAB_CLIENT_ID"))

    # Pre-flight: validate paths
    if not use_schwab and (csv_path is None or not csv_path.exists()):
        _log(
            "ERROR: SCHWAB_CLIENT_ID not set and no --csv provided (or file not found).\n"
            "  Option A: Configure Schwab API credentials in .env\n"
            "  Option B: Run with --csv data/input/tos_ytd.csv",
            error=True,
        )
        sys.exit(1)
    if not workbook.exists():
        _log(f"ERROR: Workbook not found: {workbook}", error=True)
        sys.exit(1)

    # [1/3] Backup
    if no_backup:
        _log("[1/3] Backup — Skipped (--no-backup)")
    else:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = backup_dir / f"{workbook.stem}_{timestamp}.xlsx"
        try:
            backup_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(workbook, backup_path)
            _log(f"[1/3] Backup — {backup_path}")
        except OSError as exc:
            _log(f"ERROR: Backup failed: {exc}", error=True)
            sys.exit(1)

    # [2/3] Import
    if use_schwab:
        _log("[2/3] Import — Schwab API path")
        result = subprocess.run(
            [sys.executable, str(_PROJECT_ROOT / "scripts" / "schwab_fetch_fills.py"),
             "--workbook", str(workbook)],
            check=False,
        )
        if result.returncode != 0:
            _log("ERROR: schwab_fetch_fills.py failed.", error=True)
            sys.exit(1)
        added_msg = "Schwab API import complete."
    else:
        _log("[2/3] Import — TOS CSV fallback")
        added, skipped = import_fills(
            csv_path,
            template_path=workbook,
            output_path=workbook,
            inplace=True,
            account=account,
            source_tz=args.source_tz,
        )
        added_msg = f"Added {added} fills, skipped {skipped} duplicates."
    _log(f"[2/3] Import — {added_msg}")

    # [3/3] Derive
    wb = load_workbook(workbook, data_only=False)
    if FILLS_SHEET_NAME not in wb.sheetnames:
        _log(f"ERROR: Sheet '{FILLS_SHEET_NAME}' not found. Run import first.", error=True)
        sys.exit(1)

    fills = read_fills(wb[FILLS_SHEET_NAME], stock_only=True)

    all_fills_for_options = read_fills(wb[FILLS_SHEET_NAME], stock_only=False)
    options_fills = [
        f for f in all_fills_for_options
        if f.symbol is not None
        and (f.raw_spread or "STOCK").upper() != "STOCK"
    ]

    validate_daily_flat(fills)

    trades = derive_trades(fills)
    tagged_trades = compute_tags(trades, Path("artifacts/market_data"))

    # Determine date for SQLite write (use today as default; derive from fills if available)
    from datetime import date as _date
    _run_date = _date.today().isoformat()
    if fills:
        # Use the date of the last fill (most recent trading day)
        _ts = fills[-1].timestamp
        if _ts is not None:
            try:
                _run_date = _ts.strftime("%Y-%m-%d")
            except AttributeError:
                pass

    # Dual-write: xlsx (for archive) + SQLite (primary going forward)
    export_trades(tagged_trades, wb)
    wb.save(workbook)

    # SQLite write — exports trades for the derived date
    try:
        export_trades_to_db(tagged_trades, _run_date)
        _log(f"[3/3] Derive — SQLite trades written for {_run_date}.")
    except Exception as exc:
        _log(f"WARNING: export_trades_to_db failed (xlsx still written): {exc}", error=True)

    _log(
        f"[3/3] Derive — Derived {len(tagged_trades)} trades from {len(fills)} stock fills."
        f" {len(options_fills)} options fills tracked. Dashboard updated."
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Daily journal update: backup → import TOS CSV → derive trades (Phase WF4)."
        ),
    )
    parser.add_argument(
        "--csv",
        dest="csv_path",
        type=Path,
        default=None,
        help=(
            "Path to the TOS CSV export (required when SCHWAB_CLIENT_ID is not set). "
            "Omit when Schwab API credentials are configured in .env."
        ),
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
        help="Skip workbook backup (not recommended for production runs).",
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
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    args = _build_parser().parse_args()
    try:
        run_daily_update(args)
    except SystemExit:
        raise
    except Exception as exc:
        _log(f"ERROR: {exc}", error=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
