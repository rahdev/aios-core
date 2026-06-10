"""
Unit tests for the FIFO trade derivation engine.

Tests cover all cases specified in Phase A3:
  - Simple long round-trip
  - Simple short round-trip
  - Partial close (long and short)
  - Reversal long → short
  - Reversal short → long
  - Multi-symbol isolation
  - Fee pro-rating on split-fill reversal
  - Open position not emitted
  - Deterministic sort (shuffled input → same output)
  - Timestamp collision tiebreak via external_trade_id
"""

from decimal import Decimal
from datetime import datetime, date

import pytest

from domain.trading.journal.fifo_engine import derive_trades
from domain.trading.journal.models import Fill


# ---------------------------------------------------------------------------
# Test helpers
# ---------------------------------------------------------------------------


def _dt(minute: int) -> datetime:
    """Return a naive datetime with minutes offset from a fixed base."""
    return datetime(2026, 1, 1, 9, minute, 0)


def _fill(
    side: str,
    qty: str,
    price: str,
    fill_id: str,
    symbol: str = "TSLA",
    minute: int = 0,
    commission: str = None,
    fees: str = None,
) -> Fill:
    return Fill(
        timestamp=_dt(minute),
        symbol=symbol,
        side=side,
        quantity=Decimal(qty),
        price=Decimal(price),
        commission=Decimal(commission) if commission is not None else None,
        fees=Decimal(fees) if fees is not None else None,
        external_trade_id=fill_id,
    )


# ---------------------------------------------------------------------------
# Simple long
# ---------------------------------------------------------------------------


def test_simple_long():
    fills = [
        _fill("BUY",  "100", "10.00", "A", minute=0),
        _fill("SELL", "100", "12.00", "B", minute=5),
    ]
    trades = derive_trades(fills)

    assert len(trades) == 1
    t = trades[0]
    assert t.symbol == "TSLA"
    assert t.direction == "LONG"
    assert t.total_quantity == Decimal("100")
    assert t.avg_entry_price == Decimal("10.00")
    assert t.avg_exit_price == Decimal("12.00")
    assert t.gross_pnl == Decimal("200.00")
    assert t.net_pnl == Decimal("200.00")   # no commissions
    assert t.holding_minutes == 5


def test_simple_long_loss():
    fills = [
        _fill("BUY",  "50", "20.00", "A", minute=0),
        _fill("SELL", "50", "18.00", "B", minute=10),
    ]
    trades = derive_trades(fills)
    assert len(trades) == 1
    t = trades[0]
    assert t.gross_pnl == Decimal("-100.00")
    assert t.direction == "LONG"


# ---------------------------------------------------------------------------
# Simple short
# ---------------------------------------------------------------------------


def test_simple_short():
    fills = [
        _fill("SELL", "100", "12.00", "A", minute=0),
        _fill("BUY",  "100", "10.00", "B", minute=5),
    ]
    trades = derive_trades(fills)

    assert len(trades) == 1
    t = trades[0]
    assert t.direction == "SHORT"
    assert t.total_quantity == Decimal("100")
    assert t.avg_entry_price == Decimal("12.00")
    assert t.avg_exit_price == Decimal("10.00")
    assert t.gross_pnl == Decimal("200.00")
    assert t.net_pnl == Decimal("200.00")


def test_simple_short_loss():
    fills = [
        _fill("SELL", "50", "10.00", "A", minute=0),
        _fill("BUY",  "50", "12.00", "B", minute=3),
    ]
    trades = derive_trades(fills)
    assert len(trades) == 1
    assert trades[0].gross_pnl == Decimal("-100.00")


# ---------------------------------------------------------------------------
# Partial close – long
# ---------------------------------------------------------------------------


def test_partial_close_long():
    fills = [
        _fill("BUY",  "100", "10.00", "A", minute=0),
        _fill("SELL",  "50", "12.00", "B", minute=5),   # partial — no trade yet
        _fill("SELL",  "50", "13.00", "C", minute=10),  # full close
    ]
    trades = derive_trades(fills)

    # Only one trade emitted on full close
    assert len(trades) == 1
    t = trades[0]
    assert t.direction == "LONG"
    assert t.total_quantity == Decimal("100")

    # avg exit = (50*12 + 50*13) / 100 = 12.5
    assert t.avg_exit_price == Decimal("12.5")
    # gross_pnl = (50*12 + 50*13) - (100*10) = 1250 - 1000 = 250
    assert t.gross_pnl == Decimal("250")

    assert t.holding_minutes == 10
    assert "A" in t.entry_fill_ids
    assert "B" in t.exit_fill_ids
    assert "C" in t.exit_fill_ids


def test_partial_close_long_multiple_entries():
    """Two entry fills, then two exit fills — one trade at the end."""
    fills = [
        _fill("BUY",  "50", "10.00", "A", minute=0),
        _fill("BUY",  "50", "11.00", "B", minute=1),
        _fill("SELL", "50", "12.00", "C", minute=5),
        _fill("SELL", "50", "13.00", "D", minute=10),
    ]
    trades = derive_trades(fills)
    assert len(trades) == 1
    t = trades[0]
    # avg entry = (50*10 + 50*11) / 100 = 10.5
    assert t.avg_entry_price == Decimal("10.5")
    # avg exit = (50*12 + 50*13) / 100 = 12.5
    assert t.avg_exit_price == Decimal("12.5")
    # gross_pnl = 1250 - 1050 = 200
    assert t.gross_pnl == Decimal("200")


# ---------------------------------------------------------------------------
# Partial close – short
# ---------------------------------------------------------------------------


def test_partial_close_short():
    fills = [
        _fill("SELL", "100", "15.00", "A", minute=0),
        _fill("BUY",   "50", "13.00", "B", minute=5),   # partial cover
        _fill("BUY",   "50", "12.00", "C", minute=10),  # full cover
    ]
    trades = derive_trades(fills)

    assert len(trades) == 1
    t = trades[0]
    assert t.direction == "SHORT"
    assert t.total_quantity == Decimal("100")

    # avg exit (cover prices) = (50*13 + 50*12) / 100 = 12.5
    assert t.avg_exit_price == Decimal("12.5")
    # gross_pnl = (100*15) - (50*13 + 50*12) = 1500 - 1250 = 250
    assert t.gross_pnl == Decimal("250")


# ---------------------------------------------------------------------------
# Reversal: long → short
# ---------------------------------------------------------------------------


def test_reversal_long_to_short():
    fills = [
        _fill("BUY",  "100", "10.00", "A", minute=0),
        _fill("SELL", "150", "12.00", "B", minute=5),   # closes 100 + opens short 50
    ]
    trades = derive_trades(fills)

    # One completed trade (the LONG lifecycle)
    assert len(trades) == 1
    t = trades[0]
    assert t.direction == "LONG"
    assert t.total_quantity == Decimal("100")
    assert t.gross_pnl == Decimal("200")  # (12-10)*100

    # The excess 50 remains open (no trade emitted yet)


def test_reversal_long_to_short_then_close():
    fills = [
        _fill("BUY",  "100", "10.00", "A", minute=0),
        _fill("SELL", "150", "12.00", "B", minute=5),   # closes LONG 100, opens SHORT 50
        _fill("BUY",   "50", "11.00", "C", minute=10),  # closes the SHORT 50
    ]
    trades = derive_trades(fills)

    assert len(trades) == 2

    long_trade = next(t for t in trades if t.direction == "LONG")
    short_trade = next(t for t in trades if t.direction == "SHORT")

    assert long_trade.total_quantity == Decimal("100")
    assert long_trade.gross_pnl == Decimal("200")

    assert short_trade.total_quantity == Decimal("50")
    # SHORT pnl = entry(12) - exit(11) = 1 per share * 50 = 50
    assert short_trade.gross_pnl == Decimal("50")


# ---------------------------------------------------------------------------
# Reversal: short → long
# ---------------------------------------------------------------------------


def test_reversal_short_to_long():
    fills = [
        _fill("SELL", "100", "12.00", "A", minute=0),
        _fill("BUY",  "150", "10.00", "B", minute=5),   # closes 100 + opens long 50
    ]
    trades = derive_trades(fills)

    assert len(trades) == 1
    t = trades[0]
    assert t.direction == "SHORT"
    assert t.total_quantity == Decimal("100")
    assert t.gross_pnl == Decimal("200")  # (12-10)*100


def test_reversal_short_to_long_then_close():
    fills = [
        _fill("SELL", "100", "12.00", "A", minute=0),
        _fill("BUY",  "150", "10.00", "B", minute=5),   # closes SHORT 100, opens LONG 50
        _fill("SELL",  "50", "11.00", "C", minute=10),  # closes the LONG 50
    ]
    trades = derive_trades(fills)

    assert len(trades) == 2

    short_trade = next(t for t in trades if t.direction == "SHORT")
    long_trade  = next(t for t in trades if t.direction == "LONG")

    assert short_trade.gross_pnl == Decimal("200")
    assert long_trade.gross_pnl == Decimal("50")  # (11-10)*50


# ---------------------------------------------------------------------------
# Multi-symbol isolation
# ---------------------------------------------------------------------------


def test_multi_symbol_isolation():
    fills = [
        _fill("BUY",  "100", "10.00", "A", symbol="TSLA", minute=0),
        _fill("BUY",  "200", "50.00", "B", symbol="AAPL", minute=1),
        _fill("SELL", "100", "12.00", "C", symbol="TSLA", minute=5),
        _fill("SELL", "200", "55.00", "D", symbol="AAPL", minute=6),
    ]
    trades = derive_trades(fills)

    assert len(trades) == 2

    tsla = next(t for t in trades if t.symbol == "TSLA")
    aapl = next(t for t in trades if t.symbol == "AAPL")

    assert tsla.gross_pnl == Decimal("200")    # (12-10)*100
    assert aapl.gross_pnl == Decimal("1000")   # (55-50)*200


# ---------------------------------------------------------------------------
# Fee pro-rating
# ---------------------------------------------------------------------------


def test_fee_proration_simple():
    """Commission/fees reduce net_pnl."""
    fills = [
        _fill("BUY",  "100", "10.00", "A", commission="5.00", fees="1.00"),
        _fill("SELL", "100", "12.00", "B", commission="5.00", fees="1.00"),
    ]
    trades = derive_trades(fills)

    t = trades[0]
    assert t.gross_pnl == Decimal("200")
    assert t.total_commission == Decimal("10.00")
    assert t.total_fees == Decimal("2.00")
    assert t.net_pnl == Decimal("188.00")


def test_fee_proration_reversal_split():
    """Fee on the reversal fill is pro-rated between closing and opening portions."""
    # BUY 100 @ 10, no commission
    # SELL 150 @ 12, commission=15 (covers 100 + opens short 50)
    # Expected: closing trade gets commission = 15 * (100/150) = 10
    # Opening position gets commission per unit = 15/150 * 50 = 5
    fills = [
        _fill("BUY",  "100", "10.00", "A"),
        _fill("SELL", "150", "12.00", "B", commission="15.00"),
    ]
    trades = derive_trades(fills)

    assert len(trades) == 1
    t = trades[0]
    assert t.direction == "LONG"
    # closing portion commission = 15 * 100/150 = 10
    assert t.total_commission == Decimal("10")
    assert t.gross_pnl == Decimal("200")
    assert t.net_pnl == Decimal("190")


def test_none_commission_treated_as_zero():
    """None commission/fees produce Decimal('0') — no error."""
    fills = [
        _fill("BUY",  "100", "10.00", "A"),  # commission/fees both None
        _fill("SELL", "100", "12.00", "B"),
    ]
    trades = derive_trades(fills)

    t = trades[0]
    assert t.total_commission == Decimal("0")
    assert t.total_fees == Decimal("0")
    assert t.net_pnl == t.gross_pnl


# ---------------------------------------------------------------------------
# Open position not emitted
# ---------------------------------------------------------------------------


def test_open_position_not_emitted():
    fills = [
        _fill("BUY", "100", "10.00", "A"),
    ]
    trades = derive_trades(fills)
    assert trades == []


def test_open_short_position_not_emitted():
    fills = [
        _fill("SELL", "100", "15.00", "A"),
    ]
    trades = derive_trades(fills)
    assert trades == []


# ---------------------------------------------------------------------------
# Deterministic sort (shuffled input)
# ---------------------------------------------------------------------------


def test_deterministic_sort_shuffled():
    """Same fills in any input order must produce identical output."""
    fills_ordered = [
        _fill("BUY",  "100", "10.00", "A", minute=0),
        _fill("SELL", "100", "12.00", "B", minute=5),
    ]
    fills_shuffled = [
        _fill("SELL", "100", "12.00", "B", minute=5),
        _fill("BUY",  "100", "10.00", "A", minute=0),
    ]

    trades_a = derive_trades(fills_ordered)
    trades_b = derive_trades(fills_shuffled)

    assert len(trades_a) == len(trades_b) == 1
    assert trades_a[0].trade_id == trades_b[0].trade_id
    assert trades_a[0].gross_pnl == trades_b[0].gross_pnl


# ---------------------------------------------------------------------------
# Timestamp collision tiebreak
# ---------------------------------------------------------------------------


def test_timestamp_collision_tiebreak():
    """Two fills with the same timestamp are ordered by external_trade_id."""
    # Both at minute=0; "AA" < "BB" lexicographically
    # BUY must be processed first (opens LONG), then SELL closes it
    fills = [
        _fill("SELL", "100", "12.00", "BB", minute=0),  # will be sorted second
        _fill("BUY",  "100", "10.00", "AA", minute=0),  # will be sorted first
    ]
    trades = derive_trades(fills)

    assert len(trades) == 1
    t = trades[0]
    assert t.direction == "LONG"   # AA (BUY) processed first
    assert t.gross_pnl == Decimal("200")


def test_timestamp_collision_trade_id_reproducible():
    """trade_id is identical across runs with timestamp-colliding fills."""
    fills_v1 = [
        _fill("BUY",  "100", "10.00", "AA", minute=0),
        _fill("SELL", "100", "12.00", "BB", minute=0),
    ]
    fills_v2 = [
        _fill("SELL", "100", "12.00", "BB", minute=0),
        _fill("BUY",  "100", "10.00", "AA", minute=0),
    ]

    trades_v1 = derive_trades(fills_v1)
    trades_v2 = derive_trades(fills_v2)

    assert trades_v1[0].trade_id == trades_v2[0].trade_id


# ---------------------------------------------------------------------------
# Trade ID determinism
# ---------------------------------------------------------------------------


def test_trade_id_deterministic():
    """Same fills always produce the same trade_id."""
    fills = [
        _fill("BUY",  "100", "10.00", "A", minute=0),
        _fill("SELL", "100", "12.00", "B", minute=5),
    ]
    t1 = derive_trades(fills)[0]
    t2 = derive_trades(fills)[0]
    assert t1.trade_id == t2.trade_id


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------


def test_empty_fills():
    assert derive_trades([]) == []


def test_skips_zero_quantity_fills():
    """Fills with zero or None quantity are ignored."""
    fills = [
        Fill(
            timestamp=_dt(0),
            symbol="TSLA",
            side="BUY",
            quantity=Decimal("0"),
            price=Decimal("10"),
            commission=None,
            fees=None,
            external_trade_id="Z",
        ),
        _fill("BUY",  "100", "10.00", "A", minute=1),
        _fill("SELL", "100", "12.00", "B", minute=5),
    ]
    trades = derive_trades(fills)
    assert len(trades) == 1
    assert trades[0].total_quantity == Decimal("100")


def test_holding_minutes_zero_same_timestamp():
    """open and close at same timestamp → holding_minutes == 0."""
    fills = [
        _fill("BUY",  "100", "10.00", "A", minute=3),
        _fill("SELL", "100", "12.00", "B", minute=3),
    ]
    trades = derive_trades(fills)
    assert trades[0].holding_minutes == 0


# ---------------------------------------------------------------------------
# Regression: repeated flat-to-flat cycles (account isolation bug)
# ---------------------------------------------------------------------------


def test_repeated_flat_cycles_single_account():
    """N repeated BUY/SELL clips that each individually return to flat
    must produce N separate trades — NOT one aggregated trade.

    This is the primary regression for the account-isolation bug where
    positions keyed only by symbol would merge cycles instead of emitting
    a trade each time the position returned to flat.
    """
    n_cycles = 7
    fills = []
    for i in range(n_cycles):
        fills.append(_fill("BUY",  "100", "10.00", f"B{i}", minute=i * 2))
        fills.append(_fill("SELL", "100", "12.00", f"S{i}", minute=i * 2 + 1))

    trades = derive_trades(fills)

    assert len(trades) == n_cycles, (
        f"Expected {n_cycles} separate trades (one per flat-to-flat cycle), "
        f"got {len(trades)} — engine may be accumulating across cycles"
    )
    for t in trades:
        assert t.total_quantity == Decimal("100"), (
            f"Each cycle trade must have qty=100, got {t.total_quantity}"
        )
        assert t.gross_pnl == Decimal("200")


def test_account_isolation_same_symbol():
    """Fills from two different accounts for the same symbol must produce
    independent trades — they must NEVER be merged into a single position.

    Root cause of the aggregation bug: with symbol-only position key,
    ACC2 BUY would add to ACC1's LONG, preventing flat detection for ACC1.
    """
    fills = [
        Fill(timestamp=_dt(0), symbol="TSLA", side="BUY",  quantity=Decimal("100"),
             price=Decimal("10"), commission=None, fees=None,
             account="ACC1", external_trade_id="A1"),
        Fill(timestamp=_dt(1), symbol="TSLA", side="BUY",  quantity=Decimal("100"),
             price=Decimal("10"), commission=None, fees=None,
             account="ACC2", external_trade_id="A2"),
        Fill(timestamp=_dt(2), symbol="TSLA", side="SELL", quantity=Decimal("100"),
             price=Decimal("12"), commission=None, fees=None,
             account="ACC1", external_trade_id="A3"),
        Fill(timestamp=_dt(3), symbol="TSLA", side="SELL", quantity=Decimal("100"),
             price=Decimal("12"), commission=None, fees=None,
             account="ACC2", external_trade_id="A4"),
    ]
    trades = derive_trades(fills)

    assert len(trades) == 2, (
        f"Expected 2 independent trades (one per account), got {len(trades)} — "
        f"accounts may be sharing the same position"
    )
    for t in trades:
        assert t.total_quantity == Decimal("100")
        assert t.gross_pnl == Decimal("200")


def test_account_isolation_null_account():
    """Fills with account=None are grouped under the same '' key and do not
    bleed into fills with an explicit account value."""
    fills = [
        Fill(timestamp=_dt(0), symbol="TSLA", side="BUY",  quantity=Decimal("100"),
             price=Decimal("10"), commission=None, fees=None,
             account=None, external_trade_id="N1"),
        Fill(timestamp=_dt(1), symbol="TSLA", side="BUY",  quantity=Decimal("100"),
             price=Decimal("10"), commission=None, fees=None,
             account="REAL", external_trade_id="N2"),
        Fill(timestamp=_dt(2), symbol="TSLA", side="SELL", quantity=Decimal("100"),
             price=Decimal("12"), commission=None, fees=None,
             account=None, external_trade_id="N3"),
        Fill(timestamp=_dt(3), symbol="TSLA", side="SELL", quantity=Decimal("100"),
             price=Decimal("12"), commission=None, fees=None,
             account="REAL", external_trade_id="N4"),
    ]
    trades = derive_trades(fills)

    assert len(trades) == 2
    for t in trades:
        assert t.total_quantity == Decimal("100")


# ---------------------------------------------------------------------------
# max_abs_position
# ---------------------------------------------------------------------------


class TestMaxAbsPosition:
    """max_abs_position = peak |signed position| during the trade lifecycle."""

    def test_scale_in_scale_out_matches_requirements(self):
        """Canonical example from requirements: total_qty=300, max_abs=200.

        SHORT position that scales in and out:
          t1 SELL 100  → pos -100
          t2 SELL 100  → pos -200   ← peak
          t3 BUY  100  → pos -100
          t4 SELL 100  → pos -200   ← peak (tied, no change)
          t5 BUY  100  → pos -100
          t6 BUY  100  → pos 0      → emit trade
        """
        fills = [
            _fill("SELL", "100", "100.00", "f1", minute=1),
            _fill("SELL", "100", "100.00", "f2", minute=2),
            _fill("BUY",  "100", "100.00", "f3", minute=3),
            _fill("SELL", "100", "100.00", "f4", minute=4),
            _fill("BUY",  "100", "100.00", "f5", minute=5),
            _fill("BUY",  "100", "100.00", "f6", minute=6),
        ]
        trades = derive_trades(fills)
        assert len(trades) == 1
        assert trades[0].total_quantity == Decimal("300")
        assert trades[0].max_abs_position == Decimal("200")

    def test_simple_long(self):
        """BUY 100 / SELL 100: max_abs == total_qty == 100."""
        fills = [
            _fill("BUY",  "100", "10.00", "A", minute=0),
            _fill("SELL", "100", "11.00", "B", minute=5),
        ]
        trades = derive_trades(fills)
        assert trades[0].max_abs_position == Decimal("100")

    def test_scale_in_long(self):
        """BUY 100, BUY 200, SELL 300: max_abs == total_qty == 300."""
        fills = [
            _fill("BUY",  "100", "10.00", "A", minute=0),
            _fill("BUY",  "200", "10.00", "B", minute=1),
            _fill("SELL", "300", "11.00", "C", minute=2),
        ]
        trades = derive_trades(fills)
        assert trades[0].max_abs_position == Decimal("300")
        assert trades[0].total_quantity == Decimal("300")

    def test_scale_in_partial_scale_out(self):
        """BUY 100, BUY 100, SELL 100, SELL 100: max_abs=200, total_qty=200."""
        fills = [
            _fill("BUY",  "100", "10.00", "A", minute=0),
            _fill("BUY",  "100", "10.00", "B", minute=1),
            _fill("SELL", "100", "11.00", "C", minute=2),
            _fill("SELL", "100", "11.00", "D", minute=3),
        ]
        trades = derive_trades(fills)
        assert trades[0].max_abs_position == Decimal("200")
        assert trades[0].total_quantity == Decimal("200")


# ---------------------------------------------------------------------------
# Day-bounded FIFO (Phase A4.3)
# ---------------------------------------------------------------------------

def _fill_on_date(side, qty, price, fill_id, day, hour=9, minute=0, symbol="TSLA"):
    """Fill helper that accepts an explicit date."""
    return Fill(
        timestamp=datetime(2026, 1, day, hour, minute, 0),
        symbol=symbol,
        side=side,
        quantity=Decimal(qty),
        price=Decimal(price),
        commission=None,
        fees=None,
        external_trade_id=fill_id,
    )


class TestDayBoundedFIFO:
    """Day-boundary position reset — Phase A4.3."""

    def test_day1_residual_not_emitted_day2_trades_derived(self):
        """Day 1 ends with open TSLA position (residual); day 2 closes cleanly.

        Expected: day 1 residual is silently dropped (no trade emitted);
        day 2 round-trip produces exactly one trade.
        """
        fills = [
            # Day 1: buy 100, never closed → residual +100
            _fill_on_date("BUY",  "100", "400.00", "d1_buy",  day=7, hour=9,  minute=0),
            # Day 2: independent round-trip that closes cleanly
            _fill_on_date("BUY",  "100", "410.00", "d2_buy",  day=8, hour=9,  minute=0),
            _fill_on_date("SELL", "100", "415.00", "d2_sell", day=8, hour=9,  minute=5),
        ]
        trades = derive_trades(fills)

        # Only the day-2 round-trip should be emitted
        assert len(trades) == 1
        assert trades[0].entry_fill_ids == ["d2_buy"]
        assert trades[0].symbol == "TSLA"
        assert trades[0].net_pnl == Decimal("500.00")  # (415-410)*100

    def test_clean_day_unaffected_by_boundary_detection(self):
        """Fill sequence that closes on the same day is unaffected by boundary logic."""
        fills = [
            _fill_on_date("BUY",  "100", "400.00", "buy",  day=7, hour=9, minute=0),
            _fill_on_date("SELL", "100", "405.00", "sell", day=7, hour=9, minute=5),
        ]
        trades = derive_trades(fills)

        assert len(trades) == 1
        assert trades[0].net_pnl == Decimal("500.00")  # (405-400)*100

    def test_multi_day_residuals_each_reset_independently(self):
        """Residuals on two consecutive days are each reset; day 3 trade derived."""
        fills = [
            # Day 7: open only
            _fill_on_date("BUY",  "100", "400.00", "d7_buy",  day=7, hour=9),
            # Day 8: open only (different symbol, to confirm per-symbol reset)
            _fill_on_date("BUY",  "50",  "200.00", "d8_buy",  day=8, hour=9, symbol="AMZN"),
            # Day 9: TSLA and AMZN both round-trip cleanly
            _fill_on_date("BUY",  "100", "410.00", "d9_tsla_buy",  day=9, hour=9,  symbol="TSLA"),
            _fill_on_date("SELL", "100", "415.00", "d9_tsla_sell", day=9, hour=9,  minute=5, symbol="TSLA"),
            _fill_on_date("BUY",  "50",  "205.00", "d9_amzn_buy",  day=9, hour=10, symbol="AMZN"),
            _fill_on_date("SELL", "50",  "208.00", "d9_amzn_sell", day=9, hour=10, minute=5, symbol="AMZN"),
        ]
        trades = derive_trades(fills)

        # Only day-9 round-trips emitted
        assert len(trades) == 2
        symbols = {t.symbol for t in trades}
        assert symbols == {"TSLA", "AMZN"}
