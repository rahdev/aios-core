"""
TOS-specific mapping from raw CSV strings to canonical Fill domain objects.

All type coercion is explicit. Invalid or missing required values raise
MappingError (fail-closed).  Timestamps are stored as timezone-aware UTC
datetimes in the Fill object.
"""

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Optional
from zoneinfo import ZoneInfo

import pandas as pd

from domain.trading.journal.models import Fill


class MappingError(Exception):
    """Raised when a raw value cannot be mapped to canonical form."""


# ---- individual parse functions ----


def parse_tos_timestamp(
    raw_value: str,
    source_tz: str = "America/Los_Angeles",
) -> datetime:
    """Parse TOS timestamp to a timezone-aware UTC datetime.

    Args:
        raw_value: TOS format ``M/D/YY HH:MM:SS``.
        source_tz: IANA timezone of the raw value (default US/Eastern).

    Returns:
        ``datetime`` in UTC with ``tzinfo`` set.

    Raises:
        MappingError: If *raw_value* is empty, NaN, or unparseable.
    """
    if not raw_value or (isinstance(raw_value, float) and pd.isna(raw_value)):
        raise MappingError(f"Timestamp is empty or NaN: {raw_value!r}")

    raw_value = str(raw_value)
    if pd.isna(raw_value):
        raise MappingError(f"Timestamp is NaN: {raw_value!r}")

    try:
        dt_naive = datetime.strptime(raw_value.strip(), "%m/%d/%y %H:%M:%S")
        tz = ZoneInfo(source_tz)
        dt_local = dt_naive.replace(tzinfo=tz)
        return dt_local.astimezone(timezone.utc)
    except ValueError as exc:
        raise MappingError(
            f"Invalid timestamp format: {raw_value!r}. "
            f"Expected M/D/YY HH:MM:SS. Error: {exc}"
        ) from exc


def parse_decimal(raw_value: str, field_name: str) -> Decimal:
    """Parse a string to ``Decimal`` with fail-closed error handling.

    Raises:
        MappingError: If *raw_value* is empty, NaN, or non-numeric.
    """
    if raw_value is None or (isinstance(raw_value, float) and pd.isna(raw_value)):
        raise MappingError(f"{field_name} is empty or NaN: {raw_value!r}")

    raw_str = str(raw_value).strip()
    if not raw_str:
        raise MappingError(f"{field_name} is empty or NaN: {raw_value!r}")

    try:
        return Decimal(raw_str)
    except (InvalidOperation, ValueError) as exc:
        raise MappingError(
            f"Invalid {field_name}: {raw_value!r}. "
            f"Cannot convert to Decimal. Error: {exc}"
        ) from exc


def parse_quantity(raw_value: str) -> Decimal:
    """Parse TOS quantity (may have ``+``/``-`` prefix) to unsigned Decimal.

    Returns the absolute value; direction is captured by the ``side`` field.

    Raises:
        MappingError: If *raw_value* cannot be parsed.
    """
    return abs(parse_decimal(raw_value, "quantity"))


# ---- row-level mapping ----


def map_tos_row_to_fill(
    row: pd.Series,
    account: str,
    fill_id: str,
    source_tz: str = "America/Los_Angeles",
) -> Fill:
    """Map a single TOS CSV row to a canonical ``Fill``.

    The returned ``Fill.timestamp`` is timezone-aware UTC.
    ``Fill.external_trade_id`` is the computed SHA-256 fill_id hash
    (not a broker-native identifier).

    Args:
        row: pandas Series with TOS CSV columns.
        account: Account identifier for this fill.
        fill_id: Computed SHA-256 hash from ``compute_fill_id``.
        source_tz: IANA timezone for timestamp parsing.

    Returns:
        Fully populated ``Fill`` domain object.

    Raises:
        MappingError: If any required field cannot be mapped.
    """
    try:
        symbol_raw = row["Symbol"]
        side_raw = row["Side"]
    except KeyError as exc:
        raise MappingError(f"Missing required TOS column: {exc}") from exc

    if not symbol_raw or (isinstance(symbol_raw, float) and pd.isna(symbol_raw)):
        raise MappingError(f"Symbol is empty or NaN: {symbol_raw!r}")
    if not side_raw or (isinstance(side_raw, float) and pd.isna(side_raw)):
        raise MappingError(f"Side is empty or NaN: {side_raw!r}")

    try:
        return Fill(
            timestamp=parse_tos_timestamp(row["Exec Time"], source_tz),
            symbol=str(symbol_raw).strip(),
            side=str(side_raw).strip(),
            quantity=parse_quantity(row["Qty"]),
            price=parse_decimal(row["Price"], "price"),
            commission=None,
            fees=None,
            broker="TOS",
            account=account,
            order_id=None,
            external_trade_id=fill_id,
        )
    except KeyError as exc:
        raise MappingError(f"Missing required TOS column: {exc}") from exc
    except MappingError:
        raise
