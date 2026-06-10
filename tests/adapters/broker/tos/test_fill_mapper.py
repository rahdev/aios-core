"""Tests for TOS fill mapper (Phase A2)."""

from datetime import datetime, timezone
from decimal import Decimal

import pandas as pd
import pytest

from adapters.broker.tos.fill_mapper import (
    MappingError,
    map_tos_row_to_fill,
    parse_decimal,
    parse_quantity,
    parse_tos_timestamp,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_row(**overrides) -> pd.Series:
    """Build a valid TOS CSV row as a pandas Series, with optional overrides."""
    defaults = {
        "Unnamed: 0": "",
        "Exec Time": "2/13/26 06:43:15",
        "Spread": "STOCK",
        "Side": "BUY",
        "Qty": "+100",
        "Pos Effect": "TO CLOSE",
        "Symbol": "TSLA",
        "Exp": "",
        "Strike": "",
        "Type": "STOCK",
        "Price": "411.4695",
        "Net Price": "411.4695",
        "Order Type": "MKT",
    }
    defaults.update(overrides)
    return pd.Series(defaults)


# ---------------------------------------------------------------------------
# parse_tos_timestamp
# ---------------------------------------------------------------------------

class TestParseTimestamp:

    def test_valid_timestamp_converts_to_utc(self):
        # 6:43:15 AM Pacific (PST = UTC-8) in February
        result = parse_tos_timestamp("2/13/26 06:43:15")
        expected = datetime(2026, 2, 13, 14, 43, 15, tzinfo=timezone.utc)
        assert result == expected

    def test_dst_aware_conversion(self):
        # July is PDT (UTC-7)
        result = parse_tos_timestamp("7/15/26 12:00:00")
        expected = datetime(2026, 7, 15, 19, 0, 0, tzinfo=timezone.utc)
        assert result == expected

    def test_result_is_timezone_aware(self):
        result = parse_tos_timestamp("1/1/26 09:30:00")
        assert result.tzinfo is not None

    def test_empty_string_raises(self):
        with pytest.raises(MappingError, match="empty or NaN"):
            parse_tos_timestamp("")

    def test_none_raises(self):
        with pytest.raises(MappingError, match="empty or NaN"):
            parse_tos_timestamp(None)

    def test_wrong_format_raises(self):
        with pytest.raises(MappingError, match="Invalid timestamp format"):
            parse_tos_timestamp("2026-02-13 06:43:15")

    def test_malformed_date_raises(self):
        with pytest.raises(MappingError, match="Invalid timestamp format"):
            parse_tos_timestamp("13/32/26 06:43:15")

    def test_whitespace_stripped(self):
        result = parse_tos_timestamp("  2/13/26 06:43:15  ")
        expected = datetime(2026, 2, 13, 14, 43, 15, tzinfo=timezone.utc)
        assert result == expected

    def test_deterministic(self):
        a = parse_tos_timestamp("2/13/26 06:43:15")
        b = parse_tos_timestamp("2/13/26 06:43:15")
        assert a == b


# ---------------------------------------------------------------------------
# parse_decimal
# ---------------------------------------------------------------------------

class TestParseDecimal:

    def test_valid_decimal(self):
        assert parse_decimal("123.45", "price") == Decimal("123.45")

    def test_integer_string(self):
        assert parse_decimal("100", "qty") == Decimal("100")

    def test_strips_whitespace(self):
        assert parse_decimal("  99.99  ", "price") == Decimal("99.99")

    def test_preserves_precision(self):
        assert parse_decimal("411.4695", "price") == Decimal("411.4695")

    def test_empty_string_raises(self):
        with pytest.raises(MappingError, match="empty or NaN"):
            parse_decimal("", "price")

    def test_none_raises(self):
        with pytest.raises(MappingError, match="empty or NaN"):
            parse_decimal(None, "price")

    def test_non_numeric_raises(self):
        with pytest.raises(MappingError, match="Invalid price.*Cannot convert"):
            parse_decimal("abc", "price")

    def test_field_name_in_error(self):
        with pytest.raises(MappingError, match="Invalid my_field"):
            parse_decimal("xyz", "my_field")


# ---------------------------------------------------------------------------
# parse_quantity
# ---------------------------------------------------------------------------

class TestParseQuantity:

    def test_positive_sign_stripped(self):
        assert parse_quantity("+100") == Decimal("100")

    def test_negative_becomes_positive(self):
        assert parse_quantity("-50") == Decimal("50")

    def test_no_sign(self):
        assert parse_quantity("75") == Decimal("75")

    def test_fractional(self):
        assert parse_quantity("+1.5") == Decimal("1.5")

    def test_invalid_raises(self):
        with pytest.raises(MappingError):
            parse_quantity("not_a_number")


# ---------------------------------------------------------------------------
# map_tos_row_to_fill
# ---------------------------------------------------------------------------

class TestMapTOSRowToFill:

    def test_complete_valid_row(self):
        row = _make_row()
        fill = map_tos_row_to_fill(row, account="ACCT1", fill_id="abc123")

        assert fill.timestamp == datetime(2026, 2, 13, 14, 43, 15, tzinfo=timezone.utc)
        assert fill.symbol == "TSLA"
        assert fill.side == "BUY"
        assert fill.quantity == Decimal("100")
        assert fill.price == Decimal("411.4695")
        assert fill.commission is None
        assert fill.fees is None
        assert fill.broker == "TOS"
        assert fill.account == "ACCT1"
        assert fill.order_id is None
        assert fill.external_trade_id == "abc123"

    def test_sell_side_negative_qty(self):
        row = _make_row(Side="SELL", Qty="-200", Price="500.00")
        fill = map_tos_row_to_fill(row, account="T", fill_id="id1")

        assert fill.side == "SELL"
        assert fill.quantity == Decimal("200")

    def test_whitespace_in_fields_stripped(self):
        row = _make_row(Symbol="  TSLA  ", Side="  BUY  ")
        fill = map_tos_row_to_fill(row, account="T", fill_id="id1")

        assert fill.symbol == "TSLA"
        assert fill.side == "BUY"

    def test_missing_required_column_raises(self):
        row = pd.Series({"Exec Time": "2/13/26 06:43:15"})
        with pytest.raises(MappingError, match="Missing required TOS column"):
            map_tos_row_to_fill(row, account="T", fill_id="id1")

    def test_invalid_timestamp_raises(self):
        row = _make_row(**{"Exec Time": "INVALID"})
        with pytest.raises(MappingError, match="Invalid timestamp format"):
            map_tos_row_to_fill(row, account="T", fill_id="id1")

    def test_invalid_price_raises(self):
        row = _make_row(Price="NOT_A_NUMBER")
        with pytest.raises(MappingError, match="Invalid price"):
            map_tos_row_to_fill(row, account="T", fill_id="id1")

    def test_invalid_quantity_raises(self):
        row = _make_row(Qty="BAD")
        with pytest.raises(MappingError):
            map_tos_row_to_fill(row, account="T", fill_id="id1")

    def test_empty_symbol_raises(self):
        row = _make_row(Symbol="")
        with pytest.raises(MappingError, match="Symbol is empty"):
            map_tos_row_to_fill(row, account="T", fill_id="id1")

    def test_empty_side_raises(self):
        row = _make_row(Side="")
        with pytest.raises(MappingError, match="Side is empty"):
            map_tos_row_to_fill(row, account="T", fill_id="id1")

    def test_deterministic(self):
        row = _make_row()
        fill_a = map_tos_row_to_fill(row, account="T", fill_id="id1")
        fill_b = map_tos_row_to_fill(row, account="T", fill_id="id1")
        assert fill_a == fill_b

    def test_different_account_yields_different_fill(self):
        row = _make_row()
        fill_a = map_tos_row_to_fill(row, account="ACCT_A", fill_id="id1")
        fill_b = map_tos_row_to_fill(row, account="ACCT_B", fill_id="id1")
        assert fill_a != fill_b
        assert fill_a.account == "ACCT_A"
        assert fill_b.account == "ACCT_B"
