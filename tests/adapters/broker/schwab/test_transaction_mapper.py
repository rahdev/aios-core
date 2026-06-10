"""Tests for Schwab transaction mapper."""

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from adapters.broker.schwab.transaction_mapper import (
    MappingError,
    map_schwab_transaction_to_fill,
    parse_schwab_timestamp,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_txn(**overrides) -> dict:
    """Build a valid Schwab TRADE transaction dict with optional overrides.

    Matches real API structure: CURRENCY fee items first, equity item last.
    """
    base = {
        "activityId": 99887766,
        "time": "2026-03-31T14:37:33+0000",
        "type": "TRADE",
        "netAmount": -37817.00,
        "transferItems": [
            {
                "instrument": {"assetType": "CURRENCY", "symbol": "CURRENCY_USD"},
                "amount": 0.65,
                "cost": -0.65,
                "feeType": "COMMISSION",
            },
            {
                "instrument": {"assetType": "CURRENCY", "symbol": "CURRENCY_USD"},
                "amount": 0.01,
                "cost": -0.01,
                "feeType": "SEC_FEE",
            },
            {
                "instrument": {"symbol": "TSLA", "assetType": "EQUITY"},
                "amount": 100,
                "price": 378.17,
                "positionEffect": "OPENING",
                "cost": 37817.00,
            },
        ],
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# parse_schwab_timestamp
# ---------------------------------------------------------------------------


class TestParseTimestamp:

    def test_utc_offset_zero(self):
        result = parse_schwab_timestamp("2026-03-31T14:37:33+0000")
        expected = datetime(2026, 3, 31, 14, 37, 33, tzinfo=timezone.utc)
        assert result == expected

    def test_z_suffix(self):
        result = parse_schwab_timestamp("2026-03-31T14:37:33Z")
        expected = datetime(2026, 3, 31, 14, 37, 33, tzinfo=timezone.utc)
        assert result == expected

    def test_timezone_aware_result(self):
        result = parse_schwab_timestamp("2026-01-15T09:00:00+0000")
        assert result.tzinfo is not None
        assert result.utcoffset().total_seconds() == 0

    def test_invalid_string_raises(self):
        with pytest.raises(MappingError, match="Cannot parse timestamp"):
            parse_schwab_timestamp("not-a-date")


# ---------------------------------------------------------------------------
# map_schwab_transaction_to_fill
# ---------------------------------------------------------------------------


class TestMapSchwabTransactionToFill:

    def test_equity_buy_maps_correctly(self):
        txn = _make_txn(netAmount=-37817.00)
        fill = map_schwab_transaction_to_fill(txn, account="SCHWAB_PRIMARY")
        assert fill is not None
        assert fill.symbol == "TSLA"
        assert fill.side == "BUY"
        assert fill.quantity == Decimal("100")
        assert fill.price == Decimal("378.17")
        assert fill.broker == "SCHWAB"
        assert fill.account == "SCHWAB_PRIMARY"

    def test_equity_sell_maps_correctly(self):
        # Positive netAmount = cash in = SELL
        txn = _make_txn(
            netAmount=37817.00,
            transferItems=[
                {
                    "instrument": {"symbol": "TSLA", "assetType": "EQUITY"},
                    "amount": 100,
                    "price": 378.17,
                    "positionEffect": "CLOSING",
                    "cost": 37817.00,
                }
            ],
        )
        fill = map_schwab_transaction_to_fill(txn, account="SCHWAB_PRIMARY")
        assert fill is not None
        assert fill.side == "SELL"

    def test_fill_id_uses_schwab_prefix(self):
        txn = _make_txn(activityId=12345678)
        fill = map_schwab_transaction_to_fill(txn, account="ACC")
        assert fill is not None
        assert fill.external_trade_id == "schwab_12345678"

    def test_timestamp_parsed_as_utc(self):
        txn = _make_txn(time="2026-03-31T14:37:33+0000")
        fill = map_schwab_transaction_to_fill(txn, account="ACC")
        assert fill is not None
        expected = datetime(2026, 3, 31, 14, 37, 33, tzinfo=timezone.utc)
        assert fill.timestamp == expected

    def test_non_trade_transaction_returns_none(self):
        txn = _make_txn(type="DIVIDEND")
        result = map_schwab_transaction_to_fill(txn, account="ACC")
        assert result is None

    def test_receive_and_deliver_returns_none(self):
        txn = _make_txn(type="RECEIVE_AND_DELIVER")
        result = map_schwab_transaction_to_fill(txn, account="ACC")
        assert result is None

    def test_commission_captured(self):
        # Commission read from CURRENCY transferItem with feeType=COMMISSION
        # _make_txn already includes a 0.65 COMMISSION item
        txn = _make_txn()
        fill = map_schwab_transaction_to_fill(txn, account="ACC")
        assert fill is not None
        assert fill.commission == Decimal("0.65")

    def test_fees_captured(self):
        # Fees = sum of SEC_FEE + TAF_FEE + OPT_REG_FEE items
        # _make_txn already includes a 0.01 SEC_FEE item
        txn = _make_txn()
        fill = map_schwab_transaction_to_fill(txn, account="ACC")
        assert fill is not None
        assert fill.fees == Decimal("0.01")

    def test_no_commission_field_is_none(self):
        # No CURRENCY fee items → commission and fees are None
        txn = _make_txn(transferItems=[
            {
                "instrument": {"symbol": "TSLA", "assetType": "EQUITY"},
                "amount": 100,
                "price": 378.17,
                "positionEffect": "OPENING",
                "cost": 37817.00,
            }
        ])
        fill = map_schwab_transaction_to_fill(txn, account="ACC")
        assert fill is not None
        assert fill.commission is None
        assert fill.fees is None

    def test_options_fill_mapped(self):
        txn = _make_txn(
            transferItems=[
                {
                    "instrument": {"symbol": "TSLA", "assetType": "OPTION"},
                    "amount": 1,
                    "price": 2.16,
                    "positionEffect": "OPENING",
                    "cost": 216.00,
                }
            ],
            netAmount=-216.00,
        )
        fill = map_schwab_transaction_to_fill(txn, account="ACC")
        assert fill is not None
        assert fill.symbol == "TSLA"
        assert fill.quantity == Decimal("1")

    def test_missing_activity_id_raises(self):
        txn = _make_txn()
        del txn["activityId"]
        with pytest.raises(MappingError, match="activityId"):
            map_schwab_transaction_to_fill(txn, account="ACC")

    def test_missing_time_raises(self):
        txn = _make_txn()
        del txn["time"]
        with pytest.raises(MappingError, match="time"):
            map_schwab_transaction_to_fill(txn, account="ACC")

    def test_empty_symbol_raises(self):
        txn = _make_txn(
            transferItems=[
                {
                    "instrument": {"symbol": "", "assetType": "EQUITY"},
                    "amount": 100,
                    "price": 378.17,
                    "positionEffect": "OPENING",
                    "cost": 37817.00,
                }
            ]
        )
        with pytest.raises(MappingError, match="symbol"):
            map_schwab_transaction_to_fill(txn, account="ACC")

    def test_quantity_is_absolute_value(self):
        # Schwab sometimes sends negative amounts for sells
        txn = _make_txn(
            transferItems=[
                {
                    "instrument": {"symbol": "TSLA", "assetType": "EQUITY"},
                    "amount": -100,
                    "price": 378.17,
                    "positionEffect": "CLOSING",
                    "cost": 37817.00,
                }
            ],
            netAmount=37817.00,
        )
        fill = map_schwab_transaction_to_fill(txn, account="ACC")
        assert fill is not None
        assert fill.quantity == Decimal("100")  # always positive

    def test_deterministic(self):
        txn = _make_txn()
        fill_a = map_schwab_transaction_to_fill(txn, account="ACC")
        fill_b = map_schwab_transaction_to_fill(txn, account="ACC")
        assert fill_a == fill_b
