"""
One-time migration: recompute all fill_ids in fills_clean using
source_tz="America/Los_Angeles".

Existing fills were originally imported when TOS exported timestamps in
Pacific Time (America/Los_Angeles).  After moving to Eastern Time, new
exports use America/New_York.  The normalized compute_fill_id introduced
in A4.2 converts Exec Time to UTC before hashing, so existing fill_ids
must be recomputed with source_tz=PT to match what a fresh import of the
same fills would produce.

Run once after merging A4.2, before the next /daily_update.

Usage:
    source .venv/bin/activate
    python scripts/migrate_fill_ids.py
    python scripts/migrate_fill_ids.py --workbook path/to/journal.xlsx
"""

import argparse
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import openpyxl

from adapters.broker.tos.csv_parser import EXPECTED_COLUMNS
from adapters.broker.tos.import_to_excel import compute_fill_id

# Columns in fills_clean that correspond to EXPECTED_COLUMNS (in order).
# Derived from the header row: raw_* columns start at col 13.
# col 13 = raw_unnamed_0, col 14 = raw_exec_time, ..., col 25 = raw_order_type
_RAW_COL_START = 13  # 1-based column index of raw_unnamed_0

# Timezone that existing fills were imported under.
_LEGACY_TZ = "America/Los_Angeles"

FILL_ID_COL = 12  # 1-based column L


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[migrate_fill_ids] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)


def migrate(workbook_path: Path) -> int:
    """Recompute all fill_ids in fills_clean.

    Returns the number of fill_ids migrated.
    """
    wb = openpyxl.load_workbook(workbook_path, data_only=False)
    ws = wb["fills_clean"]

    # Read all data rows into memory as dicts keyed by EXPECTED_COLUMNS.
    # row index → {col_name: raw_value}
    raw_rows = []
    for row_idx in range(2, ws.max_row + 1):
        fill_id_cell = ws.cell(row=row_idx, column=FILL_ID_COL).value
        if fill_id_cell is None:
            continue  # skip empty rows

        row_dict = {}
        for col_offset, col_name in enumerate(EXPECTED_COLUMNS):
            cell_col = _RAW_COL_START + col_offset
            val = ws.cell(row=row_idx, column=cell_col).value
            # Excel stores empty cells as None; use float('nan') so that
            # compute_fill_id produces 'nan' via str(val or ""), matching
            # what pandas dtype=str produces for NaN in the original CSV.
            row_dict[col_name] = float("nan") if val is None else str(val)

        raw_rows.append((row_idx, row_dict))

    if not raw_rows:
        _log("No fill rows found. Nothing to migrate.")
        return 0

    # Sort by content columns (same sort as import_fills) to reproduce
    # the original occurrence counts.
    sort_cols = [c for c in EXPECTED_COLUMNS if c != "Unnamed: 0"]
    raw_rows.sort(key=lambda x: tuple(x[1].get(c, "") for c in sort_cols))

    # Recompute fill_ids with legacy PT timezone.
    import pandas as pd

    content_counts: Counter = Counter()
    new_ids = []
    for row_idx, row_dict in raw_rows:
        series = pd.Series(row_dict)
        key = "|".join(str(row_dict.get(c) or "") for c in EXPECTED_COLUMNS if c != "Unnamed: 0")
        occ = content_counts[key]
        content_counts[key] += 1
        new_id = compute_fill_id(series, occurrence=occ, source_tz=_LEGACY_TZ)
        new_ids.append((row_idx, new_id))

    # Write new fill_ids back to the workbook.
    for row_idx, new_id in new_ids:
        ws.cell(row=row_idx, column=FILL_ID_COL, value=new_id)

    wb.save(workbook_path)
    return len(new_ids)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="One-time migration: recompute fill_ids with source_tz=America/Los_Angeles (A4.2)."
    )
    parser.add_argument(
        "--workbook",
        type=Path,
        default=Path("data/output/journal.xlsx"),
        help="Path to the Excel journal workbook (default: data/output/journal.xlsx).",
    )
    args = parser.parse_args()

    if not args.workbook.exists():
        _log(f"ERROR: Workbook not found: {args.workbook}", error=True)
        sys.exit(1)

    _log(f"Migrating fill_ids in {args.workbook} using source_tz={_LEGACY_TZ!r}...")
    count = migrate(args.workbook)
    _log(f"Migrated {count} fill_ids")


if __name__ == "__main__":
    main()
