"""
FIFO trade derivation engine.

Pure domain logic — no I/O, no adapter imports.

Derives closed trades from a list of canonical fills using FIFO matching.
A trade is emitted only when a position returns to flat (quantity == 0).
Open/unclosed positions at the end of the fill list are NOT emitted.

Position key:
  Positions are tracked per (account, symbol) pair.  Fills from different
  accounts for the same symbol are NEVER merged into a single position.
  account is normalised to "" when Fill.account is None.

Shorting model:
  - BUY into flat or existing LONG  → opens/adds to LONG position.
  - SELL into flat or existing SHORT → opens/adds to SHORT position.
  - SELL into existing LONG          → closes LONG lots FIFO; excess qty opens SHORT.
  - BUY into existing SHORT          → closes SHORT lots FIFO; excess qty opens LONG.
  Only one directional position per (account, symbol) at any time.

Sort key:
  Fills are sorted by (timestamp, external_trade_id) before processing.
  This ensures deterministic replay even when fills share the same timestamp
  (e.g. partial fills from a single order).

Partial-close model:
  Partial closes accumulate state on the open position. A Trade is emitted
  only when the position fully flattens. The trade captures all entry and
  exit fill_ids that contributed to the lifecycle.
"""

import hashlib
import logging
from collections import deque
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Deque, Dict, List, Optional, Tuple

_logger = logging.getLogger(__name__)

from domain.trading.journal.models import Fill, Trade


# ---------------------------------------------------------------------------
# Internal types
# ---------------------------------------------------------------------------


@dataclass
class _Lot:
    """A single open entry lot in a FIFO queue.

    commission_per_unit and fees_per_unit store the cost on a per-share/
    per-contract basis so that partial lot consumption is always accurate.
    """

    quantity: Decimal            # remaining open quantity for this lot
    price: Decimal               # entry price for this lot
    commission_per_unit: Decimal # commission per unit (normalised, never None)
    fees_per_unit: Decimal       # fees per unit (normalised, never None)
    fill_id: str


@dataclass
class _OpenPosition:
    """State for an open directional position in a single (account, symbol).

    Accumulated close fields are updated incrementally as partial-close fills
    arrive. A Trade is built from these accumulators when the position flattens.
    """

    direction: str               # "LONG" or "SHORT"
    lots: Deque[_Lot]            # remaining open lots, FIFO order
    entry_fill_ids: List[str]    # all entry fill_ids for this lifecycle
    open_timestamp: object       # timestamp of the first entry fill

    # Accumulated close state (built up across partial-close fills)
    exit_fill_ids: List[str] = field(default_factory=list)
    consumed_entry_weighted_sum: Decimal = field(default_factory=lambda: Decimal("0"))
    consumed_entry_commission: Decimal = field(default_factory=lambda: Decimal("0"))
    consumed_entry_fees: Decimal = field(default_factory=lambda: Decimal("0"))
    consumed_quantity: Decimal = field(default_factory=lambda: Decimal("0"))
    exit_weighted_sum: Decimal = field(default_factory=lambda: Decimal("0"))
    exit_commission: Decimal = field(default_factory=lambda: Decimal("0"))
    exit_fees: Decimal = field(default_factory=lambda: Decimal("0"))
    last_exit_timestamp: object = None
    # Position tracking (purely additive — does not affect FIFO math or PnL)
    open_qty: Decimal = field(default_factory=lambda: Decimal("0"))     # signed: + LONG, − SHORT
    max_abs_position: Decimal = field(default_factory=lambda: Decimal("0"))


# Position key type: (account_str, symbol_str)
_PosKey = Tuple[str, str]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _fill_sort_key(fill: Fill):
    """Composite sort key: (timestamp, external_trade_id).

    Timestamp alone is insufficient — fills within the same second
    (e.g. partial fills from a single order) share the same timestamp.
    external_trade_id (SHA-256 fill_id hash) breaks ties deterministically
    and ensures identical output regardless of input ordering.
    """
    return (fill.timestamp, fill.external_trade_id or "")


def _compute_trade_id(entry_fill_ids: List[str], exit_fill_ids: List[str]) -> str:
    """SHA-256 of sorted(entry_fill_ids + exit_fill_ids)."""
    sorted_ids = sorted(entry_fill_ids + exit_fill_ids)
    payload = "|".join(sorted_ids).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _per_unit(value: Optional[Decimal], quantity: Decimal) -> Decimal:
    """Return value/quantity, or Decimal('0') when value is None or qty is 0."""
    if value is None or quantity == Decimal("0"):
        return Decimal("0")
    return value / quantity


# ---------------------------------------------------------------------------
# Lot consumption
# ---------------------------------------------------------------------------


def _consume_lots(
    position: _OpenPosition,
    closing_qty: Decimal,
    exit_price: Decimal,
    exit_commission: Decimal,   # already pro-rated for closing_qty
    exit_fees: Decimal,         # already pro-rated for closing_qty
    exit_fill_id: str,
    exit_timestamp: object,
) -> None:
    """FIFO-consume *closing_qty* lots from *position*, accumulating close state.

    Args:
        position: The open position to partially or fully close.
        closing_qty: Quantity to close (≤ total remaining position quantity).
        exit_price: Execution price of the closing fill.
        exit_commission: Pro-rated commission for the closing portion.
        exit_fees: Pro-rated fees for the closing portion.
        exit_fill_id: fill_id of the closing fill.
        exit_timestamp: Timestamp of the closing fill.
    """
    remaining = closing_qty

    while remaining > Decimal("0") and position.lots:
        lot = position.lots[0]
        consumed = min(lot.quantity, remaining)

        position.consumed_entry_weighted_sum += lot.price * consumed
        position.consumed_entry_commission += lot.commission_per_unit * consumed
        position.consumed_entry_fees += lot.fees_per_unit * consumed
        position.consumed_quantity += consumed

        lot.quantity -= consumed
        remaining -= consumed

        if lot.quantity == Decimal("0"):
            position.lots.popleft()

    # Accumulate exit-side aggregates
    position.exit_weighted_sum += exit_price * closing_qty
    position.exit_commission += exit_commission
    position.exit_fees += exit_fees
    position.exit_fill_ids.append(exit_fill_id)
    position.last_exit_timestamp = exit_timestamp


# ---------------------------------------------------------------------------
# Trade finalisation
# ---------------------------------------------------------------------------


def _finalize_trade(position: _OpenPosition, symbol: str) -> Trade:
    """Build a completed Trade from a fully-flat position's accumulated state."""
    total_qty = position.consumed_quantity

    avg_entry = position.consumed_entry_weighted_sum / total_qty
    avg_exit = position.exit_weighted_sum / total_qty

    total_commission = position.consumed_entry_commission + position.exit_commission
    total_fees_val = position.consumed_entry_fees + position.exit_fees

    if position.direction == "LONG":
        gross_pnl = position.exit_weighted_sum - position.consumed_entry_weighted_sum
    else:  # SHORT
        gross_pnl = position.consumed_entry_weighted_sum - position.exit_weighted_sum

    net_pnl = gross_pnl - total_commission - total_fees_val

    if position.open_timestamp is not None and position.last_exit_timestamp is not None:
        delta = position.last_exit_timestamp - position.open_timestamp
        holding_minutes = int(delta.total_seconds() // 60)
    else:
        holding_minutes = 0

    trade_id = _compute_trade_id(position.entry_fill_ids, position.exit_fill_ids)

    return Trade(
        trade_id=trade_id,
        symbol=symbol,
        direction=position.direction,
        open_timestamp=position.open_timestamp,
        close_timestamp=position.last_exit_timestamp,
        total_quantity=total_qty,
        avg_entry_price=avg_entry,
        avg_exit_price=avg_exit,
        gross_pnl=gross_pnl,
        total_commission=total_commission,
        total_fees=total_fees_val,
        net_pnl=net_pnl,
        holding_minutes=holding_minutes,
        max_abs_position=position.max_abs_position,
        entry_fill_ids=list(position.entry_fill_ids),
        exit_fill_ids=list(position.exit_fill_ids),
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def derive_trades(fills: List[Fill]) -> List[Trade]:
    """Derive closed trades from canonical fills via FIFO matching.

    Args:
        fills: List of canonical ``Fill`` objects (any order; sorted internally).

    Returns:
        List of closed ``Trade`` objects in close-timestamp order.
        Open/unclosed positions at end of input are NOT included.

    Invariants:
        - Position key is (account, symbol): fills from different accounts
          for the same symbol are NEVER merged into a single position.
        - Sorts fills by (timestamp, external_trade_id) before processing.
        - One directional position per (account, symbol) at any time.
        - Emits a Trade only when position quantity reaches zero (flat).
        - Partial closes accumulate state; trade emitted on final close.
        - Reversals are atomic: close current lifecycle, open new one.
        - None commission/fees treated as Decimal("0").
        - All arithmetic in Decimal; no float operations.
    """
    sorted_fills = sorted(fills, key=_fill_sort_key)

    # (account, symbol) → _OpenPosition (absent when flat)
    positions: Dict[_PosKey, _OpenPosition] = {}

    completed_trades: List[Trade] = []
    prev_date = None

    for fill in sorted_fills:
        fill_date = fill.timestamp.date()

        # Day boundary: reset any positions still open from the previous day.
        # TOS may retroactively add fills to past dates, creating apparent
        # carry-over that would corrupt all subsequent derivation.  Resetting
        # at each calendar boundary keeps each day's trades self-contained.
        if prev_date is not None and fill_date != prev_date:
            stale = list(positions.items())
            for pos_key, pos in stale:
                _logger.warning(
                    "Day-end residual reset: %s %s open_qty=%s carried from %s"
                    " — position cleared; intraday trades for %s unaffected",
                    pos_key[1], pos.direction, pos.open_qty, prev_date, prev_date,
                )
                del positions[pos_key]
        prev_date = fill_date

        symbol = fill.symbol
        account = fill.account or ""
        pos_key: _PosKey = (account, symbol)

        side = fill.side.upper()
        qty = fill.quantity
        price = fill.price
        fill_id = fill.external_trade_id or ""

        if qty is None or qty <= Decimal("0"):
            continue
        if price is None:
            continue

        # Normalise commission/fees to Decimal("0") when None
        commission = fill.commission if fill.commission is not None else Decimal("0")
        fees = fill.fees if fill.fees is not None else Decimal("0")

        pos = positions.get(pos_key)

        # ---- FLAT: open new position ----------------------------------------
        if pos is None:
            direction = "LONG" if side == "BUY" else "SHORT"
            lot = _Lot(
                quantity=qty,
                price=price,
                commission_per_unit=_per_unit(commission, qty),
                fees_per_unit=_per_unit(fees, qty),
                fill_id=fill_id,
            )
            initial_open_qty = qty if direction == "LONG" else -qty
            positions[pos_key] = _OpenPosition(
                direction=direction,
                lots=deque([lot]),
                entry_fill_ids=[fill_id],
                open_timestamp=fill.timestamp,
                open_qty=initial_open_qty,
                max_abs_position=qty,   # initial position IS the initial peak
            )
            continue

        # ---- SAME DIRECTION: add to position --------------------------------
        same_direction = (
            (pos.direction == "LONG" and side == "BUY") or
            (pos.direction == "SHORT" and side == "SELL")
        )
        if same_direction:
            lot = _Lot(
                quantity=qty,
                price=price,
                commission_per_unit=_per_unit(commission, qty),
                fees_per_unit=_per_unit(fees, qty),
                fill_id=fill_id,
            )
            pos.lots.append(lot)
            pos.entry_fill_ids.append(fill_id)
            pos.open_qty += qty if side == "BUY" else -qty
            pos.max_abs_position = max(pos.max_abs_position, abs(pos.open_qty))
            continue

        # ---- OPPOSITE DIRECTION: close (partial, full, or reversal) ---------
        total_open_qty = sum(lot.quantity for lot in pos.lots)
        closing_qty = min(qty, total_open_qty)
        excess_qty = qty - closing_qty

        # Pro-rate this fill's costs between the closing and opening portions
        per_unit_commission = _per_unit(commission, qty)
        per_unit_fees = _per_unit(fees, qty)
        closing_commission = per_unit_commission * closing_qty
        closing_fees = per_unit_fees * closing_qty
        opening_commission = per_unit_commission * excess_qty
        opening_fees = per_unit_fees * excess_qty

        _consume_lots(
            position=pos,
            closing_qty=closing_qty,
            exit_price=price,
            exit_commission=closing_commission,
            exit_fees=closing_fees,
            exit_fill_id=fill_id,
            exit_timestamp=fill.timestamp,
        )

        # Update signed position tracker (moves toward 0; never increases max_abs)
        pos.open_qty += closing_qty if side == "BUY" else -closing_qty

        # Check if position is now flat
        remaining_open_qty = sum(lot.quantity for lot in pos.lots)

        if remaining_open_qty == Decimal("0"):
            # Position fully closed: emit trade and reset lifecycle
            trade = _finalize_trade(pos, symbol)
            completed_trades.append(trade)
            del positions[pos_key]

            if excess_qty > Decimal("0"):
                # Reversal: open new position in opposite direction
                new_direction = "SHORT" if pos.direction == "LONG" else "LONG"
                opening_lot = _Lot(
                    quantity=excess_qty,
                    price=price,
                    commission_per_unit=_per_unit(opening_commission, excess_qty),
                    fees_per_unit=_per_unit(opening_fees, excess_qty),
                    fill_id=fill_id,
                )
                new_initial_qty = excess_qty if new_direction == "LONG" else -excess_qty
                positions[pos_key] = _OpenPosition(
                    direction=new_direction,
                    lots=deque([opening_lot]),
                    entry_fill_ids=[fill_id],
                    open_timestamp=fill.timestamp,
                    open_qty=new_initial_qty,
                    max_abs_position=excess_qty,
                )
        # else: partial close — position remains open, state already accumulated

    return completed_trades
