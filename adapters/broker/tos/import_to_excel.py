"""
Idempotent import of TOS CSV fills into the Excel journal template.

Appends raw fill rows to the ``fills_clean`` sheet without modifying
any other sheet or any existing rows.  Dashboard formulas are verified
unchanged before saving.

Canonical columns A–K are always populated via deterministic mapping
from raw TOS data.  Timestamps are stored in the Fill domain object as
UTC but written to Excel as naive datetimes in the
``America/Los_Angeles`` display timezone for spreadsheet readability.
"""

import argparse
import hashlib
import logging
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pandas as pd
from openpyxl import load_workbook
from openpyxl.worksheet.worksheet import Worksheet

from adapters.broker.tos.csv_parser import EXPECTED_COLUMNS, load_raw_tos_csv
from adapters.broker.tos.fill_mapper import MappingError, map_tos_row_to_fill
from domain.trading.journal.models import Fill

# SQLite writer (lazy import to avoid hard dependency for non-DB paths)
def _get_db_session():
    from core_os.db.engine import SessionLocal
    return SessionLocal()

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

FILLS_SHEET_NAME = "fills_clean"
DASHBOARD_SHEET_NAME = "dashboard"

FILL_ID_HEADER = "fill_id"

# Number of canonical columns already in the template (A–K).
_CANONICAL_COL_COUNT = 11


def _normalize_header(raw: str) -> str:
    """Convert a raw CSV header to a ``raw_<snake_case>`` column name."""
    slug = raw.strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "_", slug)
    slug = slug.strip("_")
    return f"raw_{slug}"


RAW_HEADERS = [_normalize_header(c) for c in EXPECTED_COLUMNS]

# Display timezone for Excel timestamps.  The Fill object stores UTC
# internally; we convert to this timezone when writing to the spreadsheet
# so the values are human-readable in Apple Numbers / Google Sheets.
DISPLAY_TZ = "America/Los_Angeles"

# ---------------------------------------------------------------------------
# Core helpers
# ---------------------------------------------------------------------------


_NUMERIC_HASH_COLS = {"Price", "Net Price"}

# Columns used for content-based deduplication (excludes "Unnamed: 0" which is
# always NaN and "Net Price" which has floating-point precision noise across
# TOS re-exports — same fill can appear as 448.66667 vs 448.665).
_CONTENT_KEY_COLS = [
    c for c in EXPECTED_COLUMNS if c not in {"Unnamed: 0", "Net Price"}
]
_CONTENT_KEY_OFFSETS = [
    i for i, c in enumerate(EXPECTED_COLUMNS) if c not in {"Unnamed: 0", "Net Price"}
]


def compute_fill_id(
    row: pd.Series, occurrence: int = 0, source_tz: str = "America/Los_Angeles"
) -> str:
    """Deterministic SHA-256 hash over fill content plus occurrence count.

    ``Unnamed: 0`` is skipped (always NaN in TOS Account Trade History exports).
    ``occurrence`` is a 0-based counter of how many fills with identical content
    appeared earlier in the sorted DataFrame.  This distinguishes truly duplicate
    fills (same second, same symbol, same qty, same price) while remaining stable
    when new historical fills are inserted at earlier sort positions — unlike a
    position-based tiebreaker, which invalidates all fill_ids after the insertion
    point whenever a re-export contains new historical data.

    ``source_tz`` is the IANA timezone name for the ``Exec Time`` column in the
    CSV export.  TOS exports timestamps in the user's local timezone, which changes
    when the user moves or when DST transitions occur.  Normalizing to UTC before
    hashing ensures the same physical moment always produces the same fill_id
    regardless of which timezone TOS used at export time.

    ``Price`` and ``Net Price`` are rounded to 4 decimal places before hashing to
    absorb TOS precision changes between exports (e.g. "445.76667" → "445.7667").

    Callers are responsible for computing and passing the correct occurrence count
    (see :func:`import_fills` which tracks per-content occurrences before invoking
    this function).
    """
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo

    parts = []
    for col in EXPECTED_COLUMNS:
        if col == "Unnamed: 0":
            continue          # always NaN in TOS Account Trade History exports
        val = row.get(col)
        raw = str(val or "")
        if col == "Exec Time" and raw:
            try:
                dt = datetime.strptime(raw.strip(), "%m/%d/%y %H:%M:%S")
                dt_utc = dt.replace(tzinfo=ZoneInfo(source_tz)).astimezone(timezone.utc)
                raw = dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
            except (ValueError, KeyError):
                pass  # fall back to raw string — never crash
        elif col in _NUMERIC_HASH_COLS and raw:
            try:
                raw = f"{float(raw):.4f}"
            except ValueError:
                pass  # fall back to raw string
        parts.append(raw)
    parts.append(str(occurrence))   # tiebreaker: occurrence count, not sort position
    payload = "|".join(parts).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def snapshot_formulas(ws: Worksheet) -> Dict[str, str]:
    """Return ``{cell_coordinate: formula_string}`` for every formula cell."""
    formulas: Dict[str, str] = {}
    for row in ws.iter_rows():
        for cell in row:
            if isinstance(cell.value, str) and cell.value.startswith("="):
                formulas[cell.coordinate] = cell.value
    return formulas


# ---------------------------------------------------------------------------
# Header management
# ---------------------------------------------------------------------------


def _find_fill_id_col(ws: Worksheet) -> Optional[int]:
    """Return the 1-based column index of the ``fill_id`` header, or None."""
    for cell in ws[1]:
        if cell.value == FILL_ID_HEADER:
            return cell.column
    return None


def _val_to_str(val: object) -> str:
    """Convert a cell or Series value to a canonical string for content-key comparison.

    Empty/NaN values from both pandas (``float('nan')``) and openpyxl (``None``)
    are normalized to ``""`` so that the content key is stable across CSV reads
    and round-trips through the Excel sheet.

    Integer-valued floats (e.g. ``35.0``) are normalized to their integer form
    (``"35"``) so that a quantity stored as int in the sheet and read as float
    from a re-export CSV produce the same key.
    """
    if val is None:
        return ""
    try:
        if pd.isna(val):
            return ""
    except (TypeError, ValueError):
        pass
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    s = str(val)
    # Normalize "+35" → "35": TOS re-exports sometimes add a leading "+" to
    # positive quantities; strip it so the key matches existing sheet values.
    if s.startswith("+"):
        s = s[1:]
    return s


def _make_content_key(row: "pd.Series") -> str:
    """Deduplication key using fill identity columns but NOT Net Price.

    Two fills that differ only in ``Net Price`` precision (e.g. TOS re-export
    rounding ``448.66667`` to ``448.665``) produce the same content key and are
    treated as the same physical fill for import purposes.
    """
    return "|".join(_val_to_str(row.get(c)) for c in _CONTENT_KEY_COLS)


def _read_content_key_from_sheet(ws: "Worksheet", row_idx: int, raw_start_col: int) -> str:
    """Read the content key for an existing journal row from the raw columns."""
    parts = []
    for offset in _CONTENT_KEY_OFFSETS:
        val = ws.cell(row=row_idx, column=raw_start_col + offset).value
        parts.append(_val_to_str(val))
    return "|".join(parts)


def _ensure_headers(ws: Worksheet) -> int:
    """Ensure ``fill_id`` + raw headers exist; return ``fill_id`` column index.

    Appends headers after column K (the last canonical column) only on
    first run.  Existing canonical headers (A–K) are never modified.
    """
    col = _find_fill_id_col(ws)
    if col is not None:
        return col

    # First-run: append fill_id at column L, then raw headers at M+
    fill_id_col = _CANONICAL_COL_COUNT + 1  # column L (12)
    ws.cell(row=1, column=fill_id_col, value=FILL_ID_HEADER)
    for i, hdr in enumerate(RAW_HEADERS):
        ws.cell(row=1, column=fill_id_col + 1 + i, value=hdr)

    return fill_id_col


# ---------------------------------------------------------------------------
# Canonical column helpers (Phase A2)
# ---------------------------------------------------------------------------


def _row_canonical_empty(ws: Worksheet, row: int) -> bool:
    """Return True if ALL canonical columns (A–K) are empty for *row*."""
    for col in range(1, _CANONICAL_COL_COUNT + 1):
        if ws.cell(row=row, column=col).value is not None:
            return False
    return True


def _write_canonical_fill(ws: Worksheet, row: int, fill: Fill) -> None:
    """Write a Fill to canonical columns A–K.

    Row-atomic: writes all columns or none.  Only writes when all A–K
    cells are currently empty.

    Timestamps are written as naive datetimes in ``DISPLAY_TZ``
    (America/Los_Angeles) so the values render correctly in Apple
    Numbers and Google Sheets.  The Fill domain object retains UTC.
    """
    if not _row_canonical_empty(ws, row):
        return  # never partially overwrite

    from zoneinfo import ZoneInfo

    # A: timestamp — naive datetime in display timezone
    if fill.timestamp is not None:
        display_dt = fill.timestamp.astimezone(ZoneInfo(DISPLAY_TZ))
        ws.cell(row=row, column=1, value=display_dt.replace(tzinfo=None))
    # B: symbol
    ws.cell(row=row, column=2, value=fill.symbol or None)
    # C: side
    ws.cell(row=row, column=3, value=fill.side or None)
    # D: quantity
    if fill.quantity is not None:
        ws.cell(row=row, column=4, value=float(fill.quantity))
    # E: price
    if fill.price is not None:
        ws.cell(row=row, column=5, value=float(fill.price))
    # F: commission
    if fill.commission is not None:
        ws.cell(row=row, column=6, value=float(fill.commission))
    # G: fees
    if fill.fees is not None:
        ws.cell(row=row, column=7, value=float(fill.fees))
    # H: broker
    ws.cell(row=row, column=8, value=fill.broker or None)
    # I: account
    ws.cell(row=row, column=9, value=fill.account or None)
    # J: order_id
    ws.cell(row=row, column=10, value=fill.order_id or None)
    # K: external_trade_id (computed hash, not broker-native)
    ws.cell(row=row, column=11, value=fill.external_trade_id or None)


# ---------------------------------------------------------------------------
# Main import logic
# ---------------------------------------------------------------------------


def import_fills(
    csv_path: Path,
    template_path: Path,
    output_path: Path,
    *,
    inplace: bool = False,
    account: Optional[str] = None,
    source_tz: str = "America/Los_Angeles",
) -> Tuple[int, int]:
    """Import CSV fills into the Excel journal, idempotently.

    Canonical columns A–K are always populated via deterministic
    mapping from the raw TOS data.  ``account`` sets column I;
    pass ``None`` to leave column I empty.

    Returns ``(added, skipped)`` counts.

    Raises
    ------
    ValueError
        If the ``fills_clean`` sheet is missing from the workbook.
    RuntimeError
        If dashboard formulas are altered (should never happen).
    MappingError
        If canonical mapping fails for any row.
    """
    # 1. Load CSV via adapter
    df = load_raw_tos_csv(csv_path)

    # 1b. Sort by content columns for a deterministic ordering across re-exports.
    # TOS exports newest-first; sorting by content ensures consistent ordering
    # regardless of export order.
    _sort_cols = [c for c in EXPECTED_COLUMNS if c != "Unnamed: 0"]
    df = df.sort_values(by=_sort_cols, kind="stable").reset_index(drop=True)

    # 2. Compute fill_id for each row using occurrence-based tiebreaking.
    # For each row, count how many rows with identical content appeared earlier
    # in the sorted DataFrame and pass that count as the occurrence parameter.
    # This is stable across re-exports: inserting a new historical fill at an
    # earlier sort position does not shift the occurrence counts of other fills
    # (unless the new fill has byte-for-byte identical content to an existing one,
    # which is an extremely rare edge case for legitimate broker data).
    from collections import Counter as _Counter
    _content_counts: _Counter = _Counter()
    _fill_id_list = []
    for _idx in range(len(df)):
        _row = df.iloc[_idx]
        _key = "|".join(
            str(_row.get(c) or "") for c in EXPECTED_COLUMNS if c != "Unnamed: 0"
        )
        _occ = _content_counts[_key]
        _content_counts[_key] += 1
        _fill_id_list.append(compute_fill_id(_row, occurrence=_occ, source_tz=source_tz))
    fill_ids = pd.Series(_fill_id_list, index=df.index)

    # 3. Open workbook (preserve formulas)
    wb = load_workbook(template_path, data_only=False)

    if FILLS_SHEET_NAME not in wb.sheetnames:
        raise ValueError(
            f"Sheet '{FILLS_SHEET_NAME}' not found in workbook. "
            f"Available sheets: {wb.sheetnames}"
        )

    ws = wb[FILLS_SHEET_NAME]

    # 4. Dashboard formula snapshot (before)
    dashboard_before: Dict[str, str] = {}
    if DASHBOARD_SHEET_NAME in wb.sheetnames:
        dashboard_before = snapshot_formulas(wb[DASHBOARD_SHEET_NAME])

    # 5. Ensure headers
    fill_id_col = _ensure_headers(ws)

    # 6. Collect existing fill_ids and content keys
    existing_ids: set = set()
    raw_start_col = fill_id_col + 1  # first raw column
    from collections import Counter as _Counter2
    existing_content_key_counts: _Counter2 = _Counter2()
    for row_idx in range(2, ws.max_row + 1):
        val = ws.cell(row=row_idx, column=fill_id_col).value
        if val is not None:
            existing_ids.add(str(val))
            ck = _read_content_key_from_sheet(ws, row_idx, raw_start_col)
            existing_content_key_counts[ck] += 1

    # 7. Append new rows
    added = 0
    skipped = 0
    csv_content_key_counts: _Counter2 = _Counter2()
    mapping_errors: List[str] = []

    for idx in range(len(df)):
        fid = fill_ids.iloc[idx]
        if fid in existing_ids:
            skipped += 1
            continue

        # Secondary dedup: same fill re-exported with different Net Price precision
        row_data_pre = df.iloc[idx]
        ck = _make_content_key(row_data_pre)
        csv_content_key_counts[ck] += 1
        if csv_content_key_counts[ck] <= existing_content_key_counts[ck]:
            skipped += 1
            continue

        new_row = ws.max_row + 1
        # fill_id
        ws.cell(row=new_row, column=fill_id_col, value=fid)
        # raw columns
        row_data = row_data_pre
        for col_offset, csv_col in enumerate(EXPECTED_COLUMNS):
            val = row_data.get(csv_col)
            if pd.isna(val):
                val = ""
            ws.cell(row=new_row, column=raw_start_col + col_offset, value=val)

        try:
            fill = map_tos_row_to_fill(
                row_data, account=account, fill_id=fid, source_tz=source_tz,
            )
            _write_canonical_fill(ws, new_row, fill)
        except MappingError as exc:
            mapping_errors.append(
                f"Row {idx + 1} (fill_id={fid[:8]}...): {exc}"
            )

        existing_ids.add(fid)
        existing_content_key_counts[ck] += 1
        added += 1

    if mapping_errors:
        raise MappingError(
            f"Failed to map {len(mapping_errors)} row(s):\n"
            + "\n".join(mapping_errors)
        )

    # 8. Dashboard formula check (after)
    if DASHBOARD_SHEET_NAME in wb.sheetnames:
        dashboard_after = snapshot_formulas(wb[DASHBOARD_SHEET_NAME])
        if dashboard_before != dashboard_after:
            raise RuntimeError(
                "Dashboard formulas were modified during import. "
                "Aborting save to protect workbook integrity."
            )

    # 9. Determine save path
    save_path = template_path if inplace else output_path
    save_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(save_path)

    logger.info("Added %d new fills, skipped %d duplicates.", added, skipped)
    return added, skipped


# ---------------------------------------------------------------------------
# API-based import (Schwab / non-CSV path)
# ---------------------------------------------------------------------------


def import_fills_from_objects(
    fills: List[Fill],
    template_path: Path,
    output_path: Path,
    *,
    inplace: bool = False,
) -> Tuple[int, int]:
    """Import pre-built Fill objects into the Excel journal, idempotently.

    Same deduplication logic as import_fills() — uses external_trade_id as
    the fill_id key.  Skips CSV parsing entirely; intended for API-sourced
    fills (e.g. Schwab) where Fill objects are already constructed.

    No raw columns are written (there is no CSV row to preserve).
    Canonical columns A–K are always written from the Fill object.

    Returns (added, skipped) counts.

    Raises
    ------
    ValueError
        If the fills_clean sheet is missing from the workbook.
    RuntimeError
        If dashboard formulas are altered.
    """
    wb = load_workbook(template_path, data_only=False)

    if FILLS_SHEET_NAME not in wb.sheetnames:
        raise ValueError(
            f"Sheet '{FILLS_SHEET_NAME}' not found in workbook. "
            f"Available sheets: {wb.sheetnames}"
        )

    ws = wb[FILLS_SHEET_NAME]

    dashboard_before: Dict[str, str] = {}
    if DASHBOARD_SHEET_NAME in wb.sheetnames:
        dashboard_before = snapshot_formulas(wb[DASHBOARD_SHEET_NAME])

    fill_id_col = _ensure_headers(ws)

    # Collect existing fill_ids
    existing_ids: set = set()
    for row_idx in range(2, ws.max_row + 1):
        val = ws.cell(row=row_idx, column=fill_id_col).value
        if val is not None:
            existing_ids.add(str(val))

    added = 0
    skipped = 0

    for fill in fills:
        fid = fill.external_trade_id
        if not fid:
            logger.warning("Fill with no external_trade_id skipped: %s", fill)
            skipped += 1
            continue
        if fid in existing_ids:
            skipped += 1
            continue

        new_row = ws.max_row + 1
        ws.cell(row=new_row, column=fill_id_col, value=fid)
        _write_canonical_fill(ws, new_row, fill)
        # Write raw_spread="STOCK" so stock_only=True filter passes for API fills.
        # Options fills from the API have assetType=OPTION — leave raw_spread empty
        # so they are correctly excluded by the derive step (same as TOS CSV options).
        for col_idx in range(1, ws.max_column + 1):
            if ws.cell(1, col_idx).value == "raw_spread":
                ws.cell(row=new_row, column=col_idx, value="STOCK")
                break
        existing_ids.add(fid)
        added += 1

    if DASHBOARD_SHEET_NAME in wb.sheetnames:
        dashboard_after = snapshot_formulas(wb[DASHBOARD_SHEET_NAME])
        if dashboard_before != dashboard_after:
            raise RuntimeError(
                "Dashboard formulas were modified during import. "
                "Aborting save to protect workbook integrity."
            )

    save_path = template_path if inplace else output_path
    save_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(save_path)

    logger.info(
        "import_fills_from_objects: added %d new fills, skipped %d duplicates.",
        added,
        skipped,
    )
    return added, skipped


# ---------------------------------------------------------------------------
# SQLite dual-write
# ---------------------------------------------------------------------------


def write_fills_to_db(fills: List[Fill]) -> Tuple[int, int]:
    """Write canonical Fill objects to the SQLite ``fills`` table.

    Idempotent: rows with a duplicate ``fill_id`` (external_trade_id on the
    Fill object) are silently skipped via ON CONFLICT / IntegrityError.

    Returns ``(inserted, skipped)`` counts.
    """
    from datetime import timezone
    from zoneinfo import ZoneInfo
    from sqlalchemy.exc import IntegrityError
    from core_os.db.models import FillRecord

    _DISPLAY_TZ = "America/Los_Angeles"

    inserted = 0
    skipped = 0
    session = _get_db_session()
    try:
        for fill in fills:
            fid = fill.external_trade_id
            if not fid:
                skipped += 1
                continue

            ts = fill.timestamp
            if ts is None:
                skipped += 1
                continue
            if fill.quantity is None or fill.price is None:
                skipped += 1
                continue
            # Ensure UTC-aware
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=ZoneInfo(_DISPLAY_TZ)).astimezone(timezone.utc)
            else:
                ts = ts.astimezone(timezone.utc)

            date_str = ts.strftime("%Y-%m-%d")

            record = FillRecord(
                fill_id=fid,
                date=date_str,
                timestamp=ts,
                symbol=fill.symbol,
                side=fill.side,
                quantity=float(fill.quantity) if fill.quantity is not None else 0.0,
                price=float(fill.price) if fill.price is not None else 0.0,
                commission=float(fill.commission) if fill.commission is not None else None,
                fees=float(fill.fees) if fill.fees is not None else None,
                broker=fill.broker,
                account=fill.account,
                order_id=fill.order_id,
                raw_spread=fill.raw_spread,
            )
            try:
                with session.begin_nested():
                    session.add(record)
                inserted += 1
            except IntegrityError:
                skipped += 1

        session.commit()
    finally:
        session.close()

    logger.info("write_fills_to_db: inserted=%d skipped=%d", inserted, skipped)
    return inserted, skipped


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Import TOS CSV fills into the Excel journal (idempotent).",
    )
    parser.add_argument(
        "--csv",
        type=Path,
        default=Path("data/input/tos_ytd.csv"),
        help="Path to TOS CSV export (default: data/input/tos_ytd.csv)",
    )
    parser.add_argument(
        "--template",
        type=Path,
        default=Path("data/templates/journal_template.xlsx"),
        help="Path to Excel journal template (default: data/templates/journal_template.xlsx)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("data/output/journal.xlsx"),
        help="Output Excel path (default: data/output/journal.xlsx)",
    )
    parser.add_argument(
        "--inplace",
        action="store_true",
        help="Write back to the template file instead of --out",
    )
    parser.add_argument(
        "--account",
        type=str,
        default=None,
        help="Account identifier written to column I (optional)",
    )
    parser.add_argument(
        "--source-tz",
        type=str,
        default="America/Los_Angeles",
        help="IANA timezone of raw CSV timestamps (default: America/Los_Angeles)",
    )
    return parser


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    args = _build_parser().parse_args()
    added, skipped = import_fills(
        csv_path=args.csv,
        template_path=args.template,
        output_path=args.out,
        inplace=args.inplace,
        account=args.account,
        source_tz=args.source_tz,
    )
    print(f"Done. Added {added} new fills, skipped {skipped} duplicates.")


if __name__ == "__main__":
    main()
