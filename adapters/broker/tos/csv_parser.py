"""
ThinkOrSwim (TOS) Trade History CSV raw ingestion.

This adapter reads TOS CSV exports as raw strings with NO type coercion.
Schema validation is strict and deterministic.
"""

from pathlib import Path
from typing import List

import pandas as pd


# =============================================================================
# EXPECTED_COLUMNS: Replace this with your exact TOS export column headers.
#
# HOW TO GET YOUR COLUMNS:
# 1. Export your Trade History from TOS as CSV
# 2. Open the CSV in a text editor
# 3. Copy the first line (header row) exactly
# 4. Replace the placeholder list below with your actual columns
#
# Example (your columns may differ):
#   EXPECTED_COLUMNS = [
#       "Exec Time",
#       "Spread",
#       "Side",
#       "Qty",
#       "Pos Effect",
#       "Symbol",
#       "Exp",
#       "Strike",
#       "Type",
#       "Price",
#       "Net Price",
#       "Order Type",
#   ]
#
# IMPORTANT: Column names must match EXACTLY (case-sensitive, whitespace-sensitive).
# =============================================================================
EXPECTED_COLUMNS: List[str] = [
    "Unnamed: 0",  # Index column from TOS export
    "Exec Time",
    "Spread",
    "Side",
    "Qty",
    "Pos Effect",
    "Symbol",
    "Exp",
    "Strike",
    "Type",
    "Price",
    "Net Price",
    "Order Type",
]


class SchemaMismatchError(Exception):
    """Raised when CSV columns do not match expected schema exactly."""

    def __init__(self, expected: List[str], actual: List[str]):
        self.expected = expected
        self.actual = actual
        super().__init__(
            f"Schema mismatch.\n"
            f"Expected columns: {expected}\n"
            f"Actual columns:   {actual}"
        )


def _validate_schema(df: pd.DataFrame) -> None:
    """
    Validate that DataFrame columns match EXPECTED_COLUMNS exactly.

    Raises:
        SchemaMismatchError: If columns do not match exactly (order and names).
    """
    actual_columns = list(df.columns)
    if actual_columns != EXPECTED_COLUMNS:
        raise SchemaMismatchError(expected=EXPECTED_COLUMNS, actual=actual_columns)


def load_raw_tos_csv(path: Path) -> pd.DataFrame:
    """
    Load a TOS Trade History CSV as raw strings.

    This function:
    - Validates that the file exists
    - Reads all columns as strings (no type coercion)
    - Validates schema exactly matches EXPECTED_COLUMNS
    - Returns a deep copy (never mutates source data)

    Args:
        path: Path to the TOS CSV export file.

    Returns:
        DataFrame with all columns as string dtype.

    Raises:
        FileNotFoundError: If path does not exist.
        SchemaMismatchError: If columns do not match expected schema.
    """
    if not path.exists():
        raise FileNotFoundError(f"TOS CSV not found: {path}")

    # Read all columns as strings - NO implicit type coercion
    df = pd.read_csv(path, dtype=str)

    # Validate schema is exact
    _validate_schema(df)

    # Return deep copy - never mutate raw data
    return df.copy(deep=True)
