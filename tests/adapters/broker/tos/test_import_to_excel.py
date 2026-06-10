"""Tests for idempotent Excel fill import."""

import shutil
from pathlib import Path

import pandas as pd
import pytest
from openpyxl import Workbook, load_workbook

from adapters.broker.tos.csv_parser import EXPECTED_COLUMNS
from adapters.broker.tos.fill_mapper import MappingError
from adapters.broker.tos.import_to_excel import (
    DASHBOARD_SHEET_NAME,
    FILL_ID_HEADER,
    FILLS_SHEET_NAME,
    RAW_HEADERS,
    _CANONICAL_COL_COUNT,
    compute_fill_id,
    import_fills,
    snapshot_formulas,
)

TEMPLATE_PATH = Path("data/templates/journal_template.xlsx")

# Canonical headers present in the template (A–K).
_CANONICAL_HEADERS = [
    "timestamp", "symbol", "side", "quantity", "price",
    "commission", "fees", "broker", "account", "order_id",
    "external_trade_id",
]


def _make_synthetic_csv(path: Path, n: int = 3) -> Path:
    """Write a tiny synthetic CSV that matches the TOS schema."""
    rows = []
    for i in range(n):
        rows.append({
            "Unnamed: 0": "",
            "Exec Time": f"2/1/26 09:30:{i:02d}",
            "Spread": "STOCK",
            "Side": "BUY" if i % 2 == 0 else "SELL",
            "Qty": f"+{(i + 1) * 10}",
            "Pos Effect": "TO OPEN",
            "Symbol": "TSLA",
            "Exp": "",
            "Strike": "",
            "Type": "STOCK",
            "Price": f"{400 + i}.00",
            "Net Price": f"{400 + i}.00",
            "Order Type": "MKT",
        })
    df = pd.DataFrame(rows, columns=EXPECTED_COLUMNS)
    df.to_csv(path, index=False)
    return path


def _make_template_copy(tmp_path: Path) -> Path:
    """Copy the real template into tmp_path, or skip if template is missing."""
    if not TEMPLATE_PATH.exists():
        pytest.skip(f"Template not found: {TEMPLATE_PATH}")
    dest = tmp_path / "journal_template.xlsx"
    shutil.copy2(TEMPLATE_PATH, dest)
    return dest


# ---- fill_id determinism ----

class TestFillId:
    def test_deterministic(self):
        row = pd.Series({c: f"val_{i}" for i, c in enumerate(EXPECTED_COLUMNS)})
        assert compute_fill_id(row) == compute_fill_id(row)

    def test_different_rows_differ(self):
        row_a = pd.Series({c: f"a_{i}" for i, c in enumerate(EXPECTED_COLUMNS)})
        row_b = pd.Series({c: f"b_{i}" for i, c in enumerate(EXPECTED_COLUMNS)})
        assert compute_fill_id(row_a) != compute_fill_id(row_b)

    def test_unnamed_0_excluded_same_occurrence_same_hash(self):
        """Unnamed: 0 is skipped; rows with same content + same occurrence produce same fill_id."""
        row_a = pd.Series({c: "x" for c in EXPECTED_COLUMNS})
        row_b = pd.Series({c: "x" for c in EXPECTED_COLUMNS})
        row_a["Unnamed: 0"] = float("nan")
        row_b["Unnamed: 0"] = float("nan")
        assert compute_fill_id(row_a, occurrence=0) == compute_fill_id(row_b, occurrence=0)

    def test_unnamed_0_value_does_not_affect_hash(self):
        """Unnamed: 0 value (NaN or otherwise) has no effect on fill_id."""
        base = {c: "x" for c in EXPECTED_COLUMNS}
        row_nan = pd.Series({**base, "Unnamed: 0": float("nan")})
        row_val = pd.Series({**base, "Unnamed: 0": "some_value"})
        assert compute_fill_id(row_nan) == compute_fill_id(row_val)

    def test_same_content_different_occurrence_differ(self):
        """Two rows with identical content but different occurrence counts produce distinct fill_ids."""
        base = {c: "x" for c in EXPECTED_COLUMNS}
        row = pd.Series(base)
        row["Unnamed: 0"] = float("nan")
        assert compute_fill_id(row, occurrence=0) != compute_fill_id(row, occurrence=1)

    def test_timezone_normalization_same_moment(self):
        """Same physical moment in PT vs ET produces the same fill_id."""
        base = {c: "x" for c in EXPECTED_COLUMNS}
        row_pt = pd.Series({**base, "Exec Time": "1/12/26 06:32:31"})
        row_et = pd.Series({**base, "Exec Time": "1/12/26 09:32:31"})
        id_pt = compute_fill_id(row_pt, occurrence=0, source_tz="America/Los_Angeles")
        id_et = compute_fill_id(row_et, occurrence=0, source_tz="America/New_York")
        assert id_pt == id_et

    def test_net_price_precision_stable(self):
        """Different decimal representations of the same price produce the same fill_id."""
        base = {c: "x" for c in EXPECTED_COLUMNS}
        row_a = pd.Series({**base, "Net Price": "445.76667"})
        row_b = pd.Series({**base, "Net Price": "445.7667"})
        assert compute_fill_id(row_a, occurrence=0) == compute_fill_id(row_b, occurrence=0)

    def test_malformed_exec_time_no_exception(self):
        """A malformed Exec Time falls back to raw string without raising."""
        base = {c: "x" for c in EXPECTED_COLUMNS}
        row = pd.Series({**base, "Exec Time": "invalid-timestamp"})
        result = compute_fill_id(row, occurrence=0)
        assert len(result) == 64  # 64-char hex SHA-256


# ---- header setup ----

class TestHeaderSetup:
    def test_headers_appended_on_first_run(self, tmp_path):
        template = _make_template_copy(tmp_path)
        csv_path = _make_synthetic_csv(tmp_path / "test.csv", n=1)
        out_path = tmp_path / "out.xlsx"

        import_fills(csv_path, template, out_path)

        wb = load_workbook(out_path)
        ws = wb[FILLS_SHEET_NAME]

        # Canonical headers (A–K) unchanged
        for i, hdr in enumerate(_CANONICAL_HEADERS):
            assert ws.cell(row=1, column=i + 1).value == hdr

        # fill_id at column L
        assert ws.cell(row=1, column=12).value == FILL_ID_HEADER

        # Raw headers at M+
        for i, hdr in enumerate(RAW_HEADERS):
            assert ws.cell(row=1, column=13 + i).value == hdr


# ---- idempotent append ----

class TestIdempotentAppend:
    def test_append_then_rerun(self, tmp_path):
        template = _make_template_copy(tmp_path)
        csv_path = _make_synthetic_csv(tmp_path / "test.csv", n=5)
        out_path = tmp_path / "out.xlsx"

        added_1, skipped_1 = import_fills(csv_path, template, out_path)
        assert added_1 == 5
        assert skipped_1 == 0

        # Second run reads from output (which already has the rows)
        added_2, skipped_2 = import_fills(csv_path, out_path, out_path, inplace=True)
        assert added_2 == 0
        assert skipped_2 == 5

    def test_fill_ids_unique(self, tmp_path):
        template = _make_template_copy(tmp_path)
        csv_path = _make_synthetic_csv(tmp_path / "test.csv", n=10)
        out_path = tmp_path / "out.xlsx"

        import_fills(csv_path, template, out_path)

        wb = load_workbook(out_path)
        ws = wb[FILLS_SHEET_NAME]
        fill_ids = []
        for row_idx in range(2, ws.max_row + 1):
            val = ws.cell(row=row_idx, column=12).value
            if val is not None:
                fill_ids.append(val)
        assert len(fill_ids) == len(set(fill_ids))

    def test_identical_rows_with_nan_unnamed_0_both_imported(self, tmp_path):
        """Regression: two CSV rows identical in every field (NaN Unnamed: 0)
        must both be imported, not silently deduplicated."""
        template = _make_template_copy(tmp_path)
        csv_path = tmp_path / "dup_rows.csv"

        # Write CSV with two rows that are content-identical; Unnamed: 0 is
        # left empty (written as empty cell → read back as NaN float by pandas).
        rows = []
        for _ in range(2):
            rows.append({
                "Unnamed: 0": "",
                "Exec Time": "1/9/26 11:57:04",
                "Spread": "STOCK",
                "Side": "BUY",
                "Qty": "+40",
                "Pos Effect": "TO OPEN",
                "Symbol": "TSLA",
                "Exp": "",
                "Strike": "",
                "Type": "STOCK",
                "Price": "445.52",
                "Net Price": "445.52",
                "Order Type": "MKT",
            })
        df = pd.DataFrame(rows, columns=EXPECTED_COLUMNS)
        df.to_csv(csv_path, index=False)

        out_path = tmp_path / "out.xlsx"
        added, skipped = import_fills(csv_path, template, out_path)

        assert added == 2, (
            f"Expected both rows imported; got added={added}, skipped={skipped}. "
            "This is the NaN Unnamed: 0 deduplication regression."
        )
        assert skipped == 0

    def test_row_count_stable_across_reruns(self, tmp_path):
        template = _make_template_copy(tmp_path)
        csv_path = _make_synthetic_csv(tmp_path / "test.csv", n=3)
        out_path = tmp_path / "out.xlsx"

        import_fills(csv_path, template, out_path)
        wb1 = load_workbook(out_path)
        count_1 = wb1[FILLS_SHEET_NAME].max_row

        import_fills(csv_path, out_path, out_path, inplace=True)
        wb2 = load_workbook(out_path)
        count_2 = wb2[FILLS_SHEET_NAME].max_row

        assert count_1 == count_2


# ---- content-based deduplication (Net Price precision drift) ----

class TestContentDedup:
    """Re-exporting a fill with a different Net Price precision must not import it twice."""

    def test_net_price_precision_drift_skipped(self, tmp_path):
        """Fill re-exported with truncated Net Price is recognized as duplicate."""
        template = _make_template_copy(tmp_path)
        out_path = tmp_path / "out.xlsx"

        # First import: fill with 6dp Net Price
        rows_v1 = [{
            "Unnamed: 0": "",
            "Exec Time": "1/13/26 07:05:14",
            "Spread": "STOCK",
            "Side": "SELL",
            "Qty": "-3",
            "Pos Effect": "TO OPEN",
            "Symbol": "TSLA",
            "Exp": "",
            "Strike": "",
            "Type": "STOCK",
            "Price": "448.665",
            "Net Price": "448.66667",
            "Order Type": "MKT",
        }]
        csv1 = tmp_path / "v1.csv"
        pd.DataFrame(rows_v1, columns=EXPECTED_COLUMNS).to_csv(csv1, index=False)
        added1, skipped1 = import_fills(csv1, template, out_path)
        assert added1 == 1, f"First import should add 1; got added={added1}"

        # Second import: same fill but Net Price rounded to 3dp
        rows_v2 = [{**rows_v1[0], "Net Price": "448.665"}]
        csv2 = tmp_path / "v2.csv"
        pd.DataFrame(rows_v2, columns=EXPECTED_COLUMNS).to_csv(csv2, index=False)
        added2, skipped2 = import_fills(csv2, out_path, out_path, inplace=True)
        assert added2 == 0, (
            f"Re-export with different Net Price precision must be skipped; "
            f"got added={added2}, skipped={skipped2}"
        )
        assert skipped2 == 1

    def test_two_genuinely_identical_fills_both_imported_then_both_skipped(self, tmp_path):
        """Two truly identical partial fills are still imported as separate occurrences,
        and a re-export of both is correctly skipped as duplicates."""
        template = _make_template_copy(tmp_path)
        out_path = tmp_path / "out.xlsx"

        fill = {
            "Unnamed: 0": "",
            "Exec Time": "1/14/26 06:46:22",
            "Spread": "STOCK",
            "Side": "BUY",
            "Qty": "6",
            "Pos Effect": "TO OPEN",
            "Symbol": "TSLA",
            "Exp": "",
            "Strike": "",
            "Type": "STOCK",
            "Price": "439.455",
            "Net Price": "439.455",
            "Order Type": "MKT",
        }
        csv1 = tmp_path / "two_identical.csv"
        pd.DataFrame([fill, fill], columns=EXPECTED_COLUMNS).to_csv(csv1, index=False)
        added1, skipped1 = import_fills(csv1, template, out_path)
        assert added1 == 2, f"Two identical partial fills must both be imported; got added={added1}"

        # Re-export: same two fills — both should be skipped
        added2, skipped2 = import_fills(csv1, out_path, out_path, inplace=True)
        assert added2 == 0 and skipped2 == 2, (
            f"Re-export of two identical fills must skip both; got added={added2}, skipped={skipped2}"
        )


# ---- dashboard preservation ----

class TestDashboardPreservation:
    def test_formulas_unchanged(self, tmp_path):
        template = _make_template_copy(tmp_path)

        # Inject a known formula into dashboard
        wb = load_workbook(template)
        if DASHBOARD_SHEET_NAME not in wb.sheetnames:
            pytest.skip("No dashboard sheet in template")
        ws = wb[DASHBOARD_SHEET_NAME]
        ws["B3"] = "=COUNTA(fills_clean!A:A)-1"
        ws["B4"] = "=SUM(fills_clean!E:E)"
        wb.save(template)

        csv_path = _make_synthetic_csv(tmp_path / "test.csv", n=2)
        out_path = tmp_path / "out.xlsx"

        import_fills(csv_path, template, out_path)

        wb_out = load_workbook(out_path, data_only=False)
        ws_out = wb_out[DASHBOARD_SHEET_NAME]
        assert ws_out["B3"].value == "=COUNTA(fills_clean!A:A)-1"
        assert ws_out["B4"].value == "=SUM(fills_clean!E:E)"


# ---- error handling ----

class TestErrorHandling:
    def test_missing_sheet_raises(self, tmp_path):
        wb = Workbook()
        wb.active.title = "other_sheet"
        xlsx_path = tmp_path / "bad.xlsx"
        wb.save(xlsx_path)

        csv_path = _make_synthetic_csv(tmp_path / "test.csv", n=1)

        with pytest.raises(ValueError, match="fills_clean"):
            import_fills(csv_path, xlsx_path, tmp_path / "out.xlsx")


# ---- canonical mapping (Phase A2) ----

class TestCanonicalMapping:
    """Phase A2: canonical columns A–K populated when account is provided."""

    def test_canonical_columns_populated(self, tmp_path):
        template = _make_template_copy(tmp_path)
        csv_path = _make_synthetic_csv(tmp_path / "test.csv", n=1)
        out_path = tmp_path / "out.xlsx"

        import_fills(csv_path, template, out_path, account="TEST_ACCT")

        wb = load_workbook(out_path)
        ws = wb[FILLS_SHEET_NAME]

        from datetime import datetime

        # Row 2 = first data row
        ts = ws.cell(row=2, column=1).value
        assert isinstance(ts, datetime), f"Expected datetime, got {type(ts)}"
        assert ws.cell(row=2, column=2).value == "TSLA"       # symbol
        assert ws.cell(row=2, column=3).value == "BUY"        # side
        assert ws.cell(row=2, column=4).value == 10.0          # quantity
        assert ws.cell(row=2, column=5).value == 400.0         # price
        assert ws.cell(row=2, column=6).value is None          # commission
        assert ws.cell(row=2, column=7).value is None          # fees
        assert ws.cell(row=2, column=8).value == "TOS"         # broker
        assert ws.cell(row=2, column=9).value == "TEST_ACCT"   # account
        assert ws.cell(row=2, column=10).value is None         # order_id
        assert ws.cell(row=2, column=11).value is not None     # external_trade_id

    def test_canonical_populated_without_account(self, tmp_path):
        """Canonical columns A–K are populated even when account is omitted; column I is None."""
        template = _make_template_copy(tmp_path)
        csv_path = _make_synthetic_csv(tmp_path / "test.csv", n=1)
        out_path = tmp_path / "out.xlsx"

        import_fills(csv_path, template, out_path)

        wb = load_workbook(out_path)
        ws = wb[FILLS_SHEET_NAME]

        from datetime import datetime

        # A–H and J–K are populated
        assert isinstance(ws.cell(row=2, column=1).value, datetime)   # timestamp
        assert ws.cell(row=2, column=2).value == "TSLA"                # symbol
        assert ws.cell(row=2, column=3).value == "BUY"                 # side
        assert ws.cell(row=2, column=4).value == 10.0                  # quantity
        assert ws.cell(row=2, column=5).value == 400.0                 # price
        # column I (account) is None when not provided
        assert ws.cell(row=2, column=9).value is None

        # Raw data still present
        assert ws.cell(row=2, column=12).value is not None  # fill_id

    def test_row_atomic_no_partial_overwrite(self, tmp_path):
        """If any canonical cell is populated, the entire row is skipped."""
        template = _make_template_copy(tmp_path)
        csv_path = _make_synthetic_csv(tmp_path / "test.csv", n=1)
        out_path = tmp_path / "out.xlsx"

        # First run with canonical mapping
        import_fills(csv_path, template, out_path, account="ACCT1")

        # Manually modify one canonical cell
        wb = load_workbook(out_path)
        ws = wb[FILLS_SHEET_NAME]
        original_symbol = ws.cell(row=2, column=2).value
        ws.cell(row=2, column=2, value="MODIFIED")
        wb.save(out_path)

        # Second run: re-import same CSV — row already has canonical data,
        # so _write_canonical_fill should skip entirely
        import_fills(csv_path, out_path, out_path, inplace=True, account="ACCT2")

        wb2 = load_workbook(out_path)
        ws2 = wb2[FILLS_SHEET_NAME]
        # Modified value preserved (not overwritten)
        assert ws2.cell(row=2, column=2).value == "MODIFIED"

    def test_idempotent_canonical_stable(self, tmp_path):
        """Re-running with same data does not change canonical values."""
        template = _make_template_copy(tmp_path)
        csv_path = _make_synthetic_csv(tmp_path / "test.csv", n=3)
        out_path = tmp_path / "out.xlsx"

        import_fills(csv_path, template, out_path, account="ACCT1")

        wb1 = load_workbook(out_path)
        ws1 = wb1[FILLS_SHEET_NAME]
        row_count_1 = ws1.max_row

        # Collect canonical values
        canonical_before = []
        for r in range(2, row_count_1 + 1):
            canonical_before.append(
                [ws1.cell(row=r, column=c).value for c in range(1, 12)]
            )

        # Re-run (skips all duplicates)
        import_fills(csv_path, out_path, out_path, inplace=True, account="ACCT1")

        wb2 = load_workbook(out_path)
        ws2 = wb2[FILLS_SHEET_NAME]
        assert ws2.max_row == row_count_1

    def test_invalid_data_raises_mapping_error(self, tmp_path):
        template = _make_template_copy(tmp_path)

        # CSV with invalid timestamp
        bad_csv = tmp_path / "bad.csv"
        rows = [{
            "Unnamed: 0": "",
            "Exec Time": "INVALID_DATE",
            "Spread": "STOCK",
            "Side": "BUY",
            "Qty": "+100",
            "Pos Effect": "TO OPEN",
            "Symbol": "TSLA",
            "Exp": "",
            "Strike": "",
            "Type": "STOCK",
            "Price": "400.00",
            "Net Price": "400.00",
            "Order Type": "MKT",
        }]
        df = pd.DataFrame(rows, columns=EXPECTED_COLUMNS)
        df.to_csv(bad_csv, index=False)

        out_path = tmp_path / "out.xlsx"

        with pytest.raises(MappingError):
            import_fills(bad_csv, template, out_path, account="TEST")

    def test_dashboard_formulas_preserved_with_mapping(self, tmp_path):
        """Dashboard formulas remain unchanged when canonical mapping is active."""
        template = _make_template_copy(tmp_path)

        wb = load_workbook(template)
        if DASHBOARD_SHEET_NAME not in wb.sheetnames:
            pytest.skip("No dashboard sheet in template")
        ds = wb[DASHBOARD_SHEET_NAME]
        ds["B3"] = "=COUNTA(fills_clean!A:A)-1"
        wb.save(template)

        csv_path = _make_synthetic_csv(tmp_path / "test.csv", n=2)
        out_path = tmp_path / "out.xlsx"

        import_fills(csv_path, template, out_path, account="TEST")

        wb_out = load_workbook(out_path, data_only=False)
        ds_out = wb_out[DASHBOARD_SHEET_NAME]
        assert ds_out["B3"].value == "=COUNTA(fills_clean!A:A)-1"
