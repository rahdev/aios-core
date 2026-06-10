"""
Temporary diagnostic: compare Jan 9 2026 TSLA STOCK fills between
raw CSV and fills_clean to identify missing rows.
"""

import hashlib
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[debug_compare_csv_vs_fills] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)

CSV_PATH = Path("data/input/tos_ytd.csv")
WB_PATH  = Path("data/output/journal.xlsx")

TARGET_DATE_PREFIX = "1/9/26"
TARGET_SYMBOL      = "TSLA"
TARGET_SPREAD      = "STOCK"

EXPECTED_COLUMNS = [
    "Unnamed: 0", "Exec Time", "Spread", "Side", "Qty", "Pos Effect",
    "Symbol", "Exp", "Strike", "Type", "Price", "Net Price", "Order Type",
]


def compute_fill_id(row: pd.Series) -> str:
    parts = [str(row.get(col) or "") for col in EXPECTED_COLUMNS]
    payload = "|".join(parts).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


# ---------------------------------------------------------------------------
# Load CSV rows for target day
# ---------------------------------------------------------------------------
df = pd.read_csv(CSV_PATH, dtype=str)
mask = (
    df["Exec Time"].str.startswith(TARGET_DATE_PREFIX) &
    (df["Symbol"].str.strip() == TARGET_SYMBOL) &
    (df["Spread"].str.strip() == TARGET_SPREAD)
)
jan9_csv = df[mask].copy()
jan9_csv["_fill_id"] = jan9_csv.apply(compute_fill_id, axis=1)

csv_id_to_row = {row["_fill_id"]: row for _, row in jan9_csv.iterrows()}
_log(f"CSV  : {len(jan9_csv)} TSLA STOCK rows on {TARGET_DATE_PREFIX}")

# ---------------------------------------------------------------------------
# Load fills_clean fill_ids for target day
# ---------------------------------------------------------------------------
wb = load_workbook(WB_PATH, data_only=False)
ws = wb["fills_clean"]

# Find fill_id column (header row)
fill_id_col = None
for col in range(1, ws.max_column + 1):
    if ws.cell(row=1, column=col).value == "fill_id":
        fill_id_col = col
        break

# Find raw_exec_time column (to filter by date)
exec_time_col = None
spread_col    = None
symbol_col    = None
for col in range(1, ws.max_column + 1):
    hdr = ws.cell(row=1, column=col).value
    if hdr == "raw_exec_time":
        exec_time_col = col
    elif hdr == "raw_spread":
        spread_col = col
    elif hdr == "raw_symbol":
        symbol_col = col

fills_ids: set = set()
fills_id_to_row: dict = {}
for row_idx in range(2, ws.max_row + 1):
    fid = ws.cell(row=row_idx, column=fill_id_col).value if fill_id_col else None
    if not fid:
        continue
    exec_time = ws.cell(row=row_idx, column=exec_time_col).value if exec_time_col else ""
    spread    = ws.cell(row=row_idx, column=spread_col).value    if spread_col    else ""
    symbol    = ws.cell(row=row_idx, column=symbol_col).value    if symbol_col    else ""
    # canonical symbol col is B (col 2)
    canon_symbol = ws.cell(row=row_idx, column=2).value or ""

    if (
        str(exec_time or "").startswith(TARGET_DATE_PREFIX) and
        str(spread or "").strip() == TARGET_SPREAD and
        str(canon_symbol).strip() == TARGET_SYMBOL
    ):
        fills_ids.add(str(fid))
        fills_id_to_row[str(fid)] = row_idx

_log(f"fills_clean: {len(fills_ids)} TSLA STOCK rows on {TARGET_DATE_PREFIX}")

# ---------------------------------------------------------------------------
# Compare
# ---------------------------------------------------------------------------
csv_ids   = set(csv_id_to_row.keys())
fills_ids = fills_ids

in_csv_not_fills = csv_ids - fills_ids
in_fills_not_csv = fills_ids - csv_ids

_log(f"In CSV but NOT in fills_clean: {len(in_csv_not_fills)} row(s)")
for fid in sorted(in_csv_not_fills):
    row = csv_id_to_row[fid]
    _log(f"  fill_id={fid[:16]}...  exec_time={row['Exec Time']!r}  "
         f"side={row['Side']!r}  qty={row['Qty']!r}  price={row['Price']!r}")

_log(f"In fills_clean but NOT in CSV: {len(in_fills_not_csv)} row(s)")
for fid in sorted(in_fills_not_csv):
    _log(f"  fill_id={fid[:16]}...  sheet_row={fills_id_to_row.get(fid)}")
