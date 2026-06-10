"""Maps Schwab API transaction dicts to canonical Fill domain objects."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from domain.trading.journal.models import Fill


class MappingError(Exception):
    """Raised when a required field is missing or invalid in a transaction dict."""


def parse_schwab_timestamp(iso_str: str) -> datetime:
    """Parse Schwab ISO 8601 timestamp to UTC-aware datetime.

    Schwab format: "2026-03-31T14:37:33+0000"
    Returns: datetime(2026, 3, 31, 14, 37, 33, tzinfo=timezone.utc)
    """
    # Normalize "+0000" to "+00:00" for fromisoformat compatibility
    normalized = iso_str.replace("+0000", "+00:00").replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(normalized)
        return dt.astimezone(timezone.utc)
    except (ValueError, TypeError) as exc:
        raise MappingError(f"Cannot parse timestamp: {iso_str!r}") from exc


def _derive_side(position_effect: str, net_amount: float) -> str:
    """Derive BUY/SELL from Schwab positionEffect + netAmount sign.

    positionEffect: "OPENING" | "CLOSING"
    netAmount: negative = cash out (buy), positive = cash in (sell)

    OPENING + negative netAmount → BUY (entering long)
    OPENING + positive netAmount → SELL (entering short)
    CLOSING + positive netAmount → SELL (exiting long / sell to close)
    CLOSING + negative netAmount → BUY (exiting short / buy to close)
    """
    effect = (position_effect or "").upper()
    if net_amount < 0:
        return "BUY"
    if net_amount > 0:
        return "SELL"
    # net_amount == 0 edge case: fall back to position effect
    if effect == "OPENING":
        return "BUY"
    return "SELL"


def map_schwab_transaction_to_fill(txn: dict, account: str) -> Fill | None:
    """Map a Schwab transaction dict to a Fill object.

    Returns None for non-TRADE transactions (dividends, interest, etc.)
    so callers can safely filter with: fills = [f for f in map(...) if f]

    fill_id = f"schwab_{activityId}" — collision-free with CSV SHA-256 fill_ids.

    Raises MappingError for missing required fields.
    """
    txn_type = txn.get("type", "")
    if txn_type != "TRADE":
        return None

    activity_id = txn.get("activityId")
    if not activity_id:
        raise MappingError("Transaction missing required field: activityId")

    raw_time = txn.get("time")
    if not raw_time:
        raise MappingError(f"Transaction {activity_id} missing required field: time")

    timestamp = parse_schwab_timestamp(raw_time)

    transfer_items = txn.get("transferItems", [])
    if not transfer_items:
        raise MappingError(f"Transaction {activity_id} has no transferItems")

    # transferItems contains multiple entries: fee lines (assetType=CURRENCY) followed
    # by the equity/instrument line. Find the non-CURRENCY item with a price.
    item = None
    for ti in transfer_items:
        asset_type = ti.get("instrument", {}).get("assetType", "")
        if asset_type != "CURRENCY" and ti.get("price") is not None:
            item = ti
            break

    if item is None:
        # No tradeable instrument found — skip (e.g. pure fee adjustments)
        return None

    instrument = item.get("instrument", {})

    symbol = instrument.get("symbol", "").strip()
    if not symbol:
        raise MappingError(f"Transaction {activity_id} has empty symbol")

    raw_price = item.get("price")
    if raw_price is None:
        raise MappingError(f"Transaction {activity_id} missing price")

    raw_amount = item.get("amount")
    if raw_amount is None:
        raise MappingError(f"Transaction {activity_id} missing amount (quantity)")

    net_amount = txn.get("netAmount", 0.0)
    position_effect = item.get("positionEffect", "OPENING")
    side = _derive_side(position_effect, net_amount)

    # Commission: sum all CURRENCY fee items
    commission_raw = sum(
        ti.get("amount", 0.0) or 0.0
        for ti in transfer_items
        if ti.get("instrument", {}).get("assetType") == "CURRENCY"
        and ti.get("feeType") == "COMMISSION"
    )
    fees_raw = sum(
        ti.get("amount", 0.0) or 0.0
        for ti in transfer_items
        if ti.get("instrument", {}).get("assetType") == "CURRENCY"
        and ti.get("feeType") in ("SEC_FEE", "TAF_FEE", "OPT_REG_FEE")
    )

    commission = Decimal(str(commission_raw)) if commission_raw else None
    fees = Decimal(str(fees_raw)) if fees_raw else None

    return Fill(
        timestamp=timestamp,
        symbol=symbol,
        side=side,
        quantity=Decimal(str(abs(raw_amount))),
        price=Decimal(str(raw_price)),
        commission=commission,
        fees=fees,
        broker="SCHWAB",
        account=account,
        order_id=str(txn.get("orderId")) if txn.get("orderId") else None,
        external_trade_id=f"schwab_{activity_id}",
    )
