"""Tests for TOS CSV parser adapter."""

from pathlib import Path

import pandas as pd
import pytest

from adapters.broker.tos.csv_parser import (
    EXPECTED_COLUMNS,
    SchemaMismatchError,
    load_raw_tos_csv,
)


# Path to user's local TOS export (gitignored)
TOS_CSV_PATH = Path("data/input/tos_ytd.csv")

SKIP_MSG = (
    f"TOS CSV not found at {TOS_CSV_PATH}. "
    "Place your TOS Trade History export there to run this test."
)


class TestTOSCSVLoader:
    """Tests for TOS CSV loading functionality."""

    def test_csv_loads_without_crash(self):
        """Test that CSV loads successfully if file exists."""
        if not TOS_CSV_PATH.exists():
            pytest.skip(SKIP_MSG)

        df = load_raw_tos_csv(TOS_CSV_PATH)

        assert df is not None
        assert not df.empty, "CSV loaded but DataFrame is empty"

    def test_schema_is_exact(self):
        """Test that loaded CSV columns match EXPECTED_COLUMNS exactly."""
        if not TOS_CSV_PATH.exists():
            pytest.skip(SKIP_MSG)

        df = load_raw_tos_csv(TOS_CSV_PATH)

        assert list(df.columns) == EXPECTED_COLUMNS, (
            f"Column mismatch.\n"
            f"Expected: {EXPECTED_COLUMNS}\n"
            f"Actual:   {list(df.columns)}"
        )

    def test_idempotent_load(self):
        """Test that loading twice produces identical results."""
        if not TOS_CSV_PATH.exists():
            pytest.skip(SKIP_MSG)

        df1 = load_raw_tos_csv(TOS_CSV_PATH)
        df2 = load_raw_tos_csv(TOS_CSV_PATH)

        assert df1.equals(df2), "Multiple loads should produce identical DataFrames"

    def test_schema_mismatch_fails(self, tmp_path: Path):
        """Test that wrong headers raise SchemaMismatchError."""
        # Create a bad CSV with wrong headers
        bad_csv = tmp_path / "bad.csv"
        bad_csv.write_text("Wrong,Headers,Here\n1,2,3\n")

        with pytest.raises(SchemaMismatchError) as exc_info:
            load_raw_tos_csv(bad_csv)

        assert exc_info.value.expected == EXPECTED_COLUMNS
        assert exc_info.value.actual == ["Wrong", "Headers", "Here"]

    def test_file_not_found_raises(self, tmp_path: Path):
        """Test that missing file raises FileNotFoundError."""
        missing = tmp_path / "does_not_exist.csv"

        with pytest.raises(FileNotFoundError):
            load_raw_tos_csv(missing)

    def test_all_columns_are_strings(self):
        """Test that all columns are loaded as string dtype (no numeric coercion)."""
        if not TOS_CSV_PATH.exists():
            pytest.skip(SKIP_MSG)

        df = load_raw_tos_csv(TOS_CSV_PATH)

        for col in df.columns:
            # Accept both 'object' (legacy) and 'string'/'str' (pandas 2.0+)
            dtype_str = str(df[col].dtype)
            is_string_like = dtype_str in ("object", "string", "str")
            assert is_string_like, (
                f"Column '{col}' should be string type, got {df[col].dtype}"
            )

    def test_returns_deep_copy(self):
        """Test that returned DataFrame is a deep copy."""
        if not TOS_CSV_PATH.exists():
            pytest.skip(SKIP_MSG)

        df1 = load_raw_tos_csv(TOS_CSV_PATH)
        df2 = load_raw_tos_csv(TOS_CSV_PATH)

        # Modify df1
        if not df1.empty:
            df1.iloc[0, 0] = "MODIFIED"

        # df2 should be unaffected
        assert not df1.equals(df2), "Deep copy should allow independent modification"
