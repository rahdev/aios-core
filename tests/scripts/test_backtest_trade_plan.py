"""Unit tests for scripts/backtest_trade_plan.py — no live DB or API calls."""
import sys
from datetime import datetime, timedelta
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import pytest

from scripts.backtest_trade_plan import filter_setups, run_backtest_day


def _make_bars(n: int, base: float, delta: float) -> list[dict]:
    """Build n synthetic 1-min bars starting at base, each moving by delta."""
    from datetime import datetime, timedelta
    bars = []
    ts = datetime(2026, 5, 8, 6, 30)  # 6:30 AM PST (regular session)
    for i in range(n):
        close = base + i * delta
        bars.append({
            "open":   close,
            "high":   close + 0.10,
            "low":    close - 0.10,
            "close":  close,
            "volume": 1000,
            "ts":     ts + timedelta(minutes=i),
        })
    return bars


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_setup(
    rank: str = "PRIMARY",
    direction: str = "LONG",
    zone_low: float = 300.0,
    zone_high: float = 302.0,
    target_1: float = 312.0,
    target_2: float = 318.0,
    stop: float = 297.5,
) -> dict:
    return {
        "rank":          rank,
        "direction":     direction,
        "zone_low":      zone_low,
        "zone_high":     zone_high,
        "level_type":    "PDH",
        "setup_type":    "trap",
        "entry_type":    "Fade",
        "entry_trigger": "rejection candle",
        "stop":          stop,
        "target_1":      target_1,
        "target_2":      target_2,
        "notes":         None,
    }


def _make_plan(setups: list[dict]) -> dict:
    return {
        "setups":                  setups,
        "no_trade_zone_low":       None,
        "no_trade_zone_high":      None,
        "no_trade_reason":         None,
        "market_state":            "test",
        "market_state_detail":     "test detail",
        "prior_week_context_shift": "test shift",
        "opening_scenarios":       {"open_high": "", "open_low": "", "gap_scenario": ""},
        "key_shift":               None,
    }


# ---------------------------------------------------------------------------
# TestFilterSetups
# ---------------------------------------------------------------------------

class TestFilterSetups:
    def test_long_setup_passes_min_room(self):
        """LONG setup where target_1 - zone_high >= min_room → included."""
        s = _make_setup(direction="LONG", zone_high=302.0, target_1=315.0)
        result = filter_setups([s], min_room=10.0)
        assert len(result) == 1

    def test_long_setup_fails_min_room(self):
        """LONG setup where target_1 - zone_high < min_room → excluded."""
        s = _make_setup(direction="LONG", zone_high=302.0, target_1=308.0)
        result = filter_setups([s], min_room=10.0)
        assert len(result) == 0

    def test_short_setup_passes_min_room(self):
        """SHORT setup where zone_low - target_1 >= min_room → included."""
        s = _make_setup(direction="SHORT", zone_low=300.0, target_1=285.0)
        result = filter_setups([s], min_room=10.0)
        assert len(result) == 1

    def test_short_setup_fails_min_room(self):
        """SHORT setup where zone_low - target_1 < min_room → excluded."""
        s = _make_setup(direction="SHORT", zone_low=300.0, target_1=295.0)
        result = filter_setups([s], min_room=10.0)
        assert len(result) == 0

    def test_unknown_direction_skipped(self):
        """Setup with unknown direction is skipped (fail-closed)."""
        s = _make_setup(direction="UNKNOWN")
        result = filter_setups([s], min_room=0.0)
        assert len(result) == 0

    def test_min_room_zero_passes_all_valid(self):
        """min_room=0 passes any setup with valid direction."""
        setups = [
            _make_setup(direction="LONG", zone_high=302.0, target_1=303.0),
            _make_setup(direction="SHORT", zone_low=300.0, target_1=299.0),
        ]
        result = filter_setups(setups, min_room=0.0)
        assert len(result) == 2

    def test_rank_order_preserved(self):
        """Output preserves PRIMARY → SECONDARY → TERTIARY order."""
        setups = [
            _make_setup(rank="TERTIARY", direction="LONG", target_1=315.0),
            _make_setup(rank="PRIMARY",  direction="LONG", target_1=315.0),
            _make_setup(rank="SECONDARY",direction="LONG", target_1=315.0),
        ]
        result = filter_setups(setups, min_room=0.0)
        assert [s["rank"] for s in result] == ["TERTIARY", "PRIMARY", "SECONDARY"]


# ---------------------------------------------------------------------------
# TestRunBacktestDay (trade plan)
# ---------------------------------------------------------------------------

class TestRunBacktestDayPlan:
    def test_no_plan_returns_no_trade(self):
        """None plan → NO_TRADE."""
        bars = _make_bars(10, base=310.0, delta=0.0)
        result = run_backtest_day(
            "2026-05-08", plan=None, bars=bars,
            shares=100, target_pts=10.0, stop_pts=2.5,
            proximity_pct=0.003, min_room=0.0,
        )
        assert result["outcome"] == "NO_TRADE"

    def test_no_bars_returns_no_trade(self):
        """Empty bars → NO_TRADE."""
        plan = _make_plan([_make_setup(direction="LONG", target_1=315.0)])
        result = run_backtest_day(
            "2026-05-08", plan=plan, bars=[],
            shares=100, target_pts=10.0, stop_pts=2.5,
            proximity_pct=0.003, min_room=0.0,
        )
        assert result["outcome"] == "NO_TRADE"

    def test_win_long_setup(self):
        """Price touches LONG zone, rallies through target → WIN."""
        setup = _make_setup(direction="LONG", zone_low=300.0, zone_high=302.0, target_1=315.0)
        plan = _make_plan([setup])

        bars = (
            _make_bars(3, base=310.0, delta=-4.0)   # 310→306→302: touches zone
            + _make_bars(7, base=303.0, delta=2.0)  # rallies past target
        )
        result = run_backtest_day(
            "2026-05-08", plan=plan, bars=bars,
            shares=100, target_pts=10.0, stop_pts=2.5,
            proximity_pct=0.003, min_room=0.0,
        )
        assert result["outcome"] == "WIN"
        assert result["pnl"] == pytest.approx(1000.0)
        assert "PRIMARY" in result["level_type"]

    def test_loss_short_setup_stopped(self):
        """Price touches SHORT zone, rallies through stop → LOSS."""
        setup = _make_setup(direction="SHORT", zone_low=300.0, zone_high=302.0,
                            target_1=288.0, stop=304.5)
        plan = _make_plan([setup])

        bars = (
            _make_bars(3, base=294.0, delta=3.0)    # rises into zone
            + _make_bars(7, base=302.0, delta=1.0)  # continues up through stop
        )
        result = run_backtest_day(
            "2026-05-08", plan=plan, bars=bars,
            shares=100, target_pts=10.0, stop_pts=2.5,
            proximity_pct=0.003, min_room=0.0,
        )
        assert result["outcome"] == "LOSS"
        assert result["pnl"] == pytest.approx(-250.0)

    def test_primary_setup_takes_precedence(self):
        """PRIMARY setup is attempted before SECONDARY."""
        primary = _make_setup(rank="PRIMARY",   direction="LONG",
                              zone_low=300.0, zone_high=302.0, target_1=315.0)
        secondary = _make_setup(rank="SECONDARY", direction="SHORT",
                                zone_low=320.0, zone_high=322.0, target_1=308.0)
        plan = _make_plan([primary, secondary])

        bars = (
            _make_bars(3, base=310.0, delta=-4.0)
            + _make_bars(7, base=303.0, delta=2.0)
        )
        result = run_backtest_day(
            "2026-05-08", plan=plan, bars=bars,
            shares=100, target_pts=10.0, stop_pts=2.5,
            proximity_pct=0.003, min_room=0.0,
        )
        assert "PRIMARY" in result["level_type"]

    def test_no_touch_returns_no_trade(self):
        """Price never reaches plan zone → NO_TRADE."""
        setup = _make_setup(direction="LONG", zone_low=300.0, zone_high=302.0, target_1=315.0)
        plan = _make_plan([setup])

        bars = _make_bars(10, base=350.0, delta=0.0)  # far from zone
        result = run_backtest_day(
            "2026-05-08", plan=plan, bars=bars,
            shares=100, target_pts=10.0, stop_pts=2.5,
            proximity_pct=0.003, min_room=0.0,
        )
        assert result["outcome"] == "NO_TRADE"
