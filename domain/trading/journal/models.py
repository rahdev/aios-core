"""
Core canonical models for the trading journal.

These models define the broker-agnostic representation of trading data.
Adapters map broker-specific formats to these canonical models.
"""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import List, Optional


@dataclass
class Fill:
    """
    Canonical representation of a trade fill.

    This is the broker-agnostic model that all broker adapters
    map to.

    Attributes:
        timestamp: Execution time in UTC (timezone-aware).
        symbol: Trading symbol/ticker.
        side: Buy/Sell indicator (placeholder; later becomes Enum).
        quantity: Number of shares/contracts (absolute value).
        price: Execution price.
        commission: Broker commission (None if unavailable).
        fees: Additional fees (None if unavailable).
        broker: Broker identifier (e.g. "TOS").
        account: Account identifier.
        order_id: Broker-native order ID (None if unavailable).
        external_trade_id: Computed fill_id hash (not broker-native).
    """

    timestamp: Optional[datetime]
    symbol: str
    side: str  # Placeholder; later becomes Enum (BUY/SELL)
    quantity: Optional[Decimal]
    price: Optional[Decimal]
    commission: Optional[Decimal]
    fees: Optional[Decimal]
    broker: Optional[str] = None
    account: Optional[str] = None
    order_id: Optional[str] = None
    external_trade_id: Optional[str] = None
    raw_spread: Optional[str] = None


@dataclass
class Trade:
    """
    A closed trade lifecycle (flat → open → flat).

    Derived deterministically from canonical fills via FIFO matching.
    Only emitted when a position returns to flat (quantity == 0).

    Attributes:
        trade_id: SHA-256 of sorted(entry_fill_ids + exit_fill_ids).
        symbol: Trading symbol/ticker.
        direction: "LONG" or "SHORT" — internal only, not written to Excel.
        open_timestamp: Timestamp of the first entry fill.
        close_timestamp: Timestamp of the last exit fill.
        total_quantity: Total matched quantity (absolute, Decimal).
        avg_entry_price: Weighted average entry price (Decimal).
        avg_exit_price: Weighted average exit price (Decimal).
        gross_pnl: Pre-cost P/L (Decimal, signed).
        total_commission: Sum of pro-rated commissions (Decimal).
        total_fees: Sum of pro-rated fees (Decimal).
        net_pnl: gross_pnl - total_commission - total_fees (Decimal).
        holding_minutes: Integer minutes from open to close.
        max_abs_position: Peak absolute position size during this trade lifecycle.
            Equals max(abs(signed_running_position)) across all fills.  Always
            ≤ total_quantity for scale-in/scale-out trades.
        entry_fill_ids: fill_ids of constituent entry fills (internal).
        exit_fill_ids: fill_ids of constituent exit fills (internal).
    """

    trade_id: str
    symbol: str
    direction: str          # "LONG" or "SHORT"
    open_timestamp: datetime
    close_timestamp: datetime
    total_quantity: Decimal
    avg_entry_price: Decimal
    avg_exit_price: Decimal
    gross_pnl: Decimal
    total_commission: Decimal
    total_fees: Decimal
    net_pnl: Decimal
    holding_minutes: int
    max_abs_position: Decimal  # Peak absolute position during this trade lifecycle
    # Internal bookkeeping — not written to Excel
    entry_fill_ids: List[str] = field(default_factory=list)
    exit_fill_ids: List[str] = field(default_factory=list)

    # --- Auto-computed tags (columns 15–28 in trades_derived) ---
    auction_state: str = ""
    setup_tag: str = ""
    trade_allowed: str = ""
    location_tag: str = ""
    market_state: str = ""
    acceptance_type: str = ""
    setup_quality: int = 0
    vwap_condition: str = ""
    entry_type: str = ""
    decision_quality: str = ""
    mae: float = 0.0            # Maximum Adverse Excursion ($)
    mfe: float = 0.0            # Maximum Favorable Excursion ($)
    vwap_at_entry: float = 0.0  # VWAP value at trade open (0.0 if bars unavailable)

    # --- Manual-only tags (never overwritten by pipeline) ---
    execution_quality: str = ""   # 1–5 rating
    mistake_tag: str = ""         # categorical mistake label
