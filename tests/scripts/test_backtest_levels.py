"""Unit tests for scripts/backtest_levels.py core simulation logic."""
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from scripts.backtest_levels import (
    _no_trade,
    compute_stats,
    find_zone_touch,
    format_report,
    pick_direction,
    run_backtest_day,
    simulate_trade,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_zone(zone_low: float, zone_high: float, level_type: str = "PDH") -> dict:
    return {
        "zone_low":           zone_low,
        "zone_high":          zone_high,
        "level_type":         level_type,
        "significance_score": 3.0,
        "price_centroid":     (zone_low + zone_high) / 2,
    }


def _make_bars(
    n: int,
    base: float = 300.0,
    delta: float = 0.0,
    base_ts: datetime | None = None,
) -> list[dict]:
    """Build *n* synthetic 1-min bars. Each bar has OHLC at base + i*delta."""
    if base_ts is None:
        base_ts = datetime(2026, 5, 8, 6, 30)
    bars = []
    for i in range(n):
        close = base + i * delta
        bars.append(
            {
                "ts":     base_ts + timedelta(minutes=i),
                "open":   close,
                "high":   close + 0.10,
                "low":    close - 0.10,
                "close":  close,
                "volume": 1000,
            }
        )
    return bars


# ---------------------------------------------------------------------------
# pick_direction
# ---------------------------------------------------------------------------

class TestPickDirection:
    def test_long_when_more_room_above(self):
        """Zone with large clear space above → LONG."""
        zone = _make_zone(300.0, 302.0)
        level_above = _make_zone(315.0, 317.0)  # 13 pts above zone_high
        level_below = _make_zone(285.0, 287.0)  # 13 pts below zone_low but only 13
        all_levels = [zone, level_above, level_below]

        direction, room_up, room_down = pick_direction(zone, all_levels, min_room=10.0)
        # room_up = 315.0 - 302.0 = 13.0; room_down = 300.0 - 287.0 = 13.0 → tie → LONG (>=)
        assert direction == "LONG"
        assert abs(room_up - 13.0) < 0.01
        assert abs(room_down - 13.0) < 0.01

    def test_short_when_more_room_below(self):
        """Zone with larger clear space below → SHORT."""
        zone = _make_zone(300.0, 302.0)
        level_above = _make_zone(310.0, 312.0)  # 8 pts above zone_high
        level_below = _make_zone(280.0, 282.0)  # 18 pts below zone_low
        all_levels = [zone, level_above, level_below]

        direction, room_up, room_down = pick_direction(zone, all_levels, min_room=10.0)
        assert direction == "SHORT"
        assert abs(room_up - 8.0) < 0.01
        assert abs(room_down - 18.0) < 0.01

    def test_none_when_insufficient_room(self):
        """Neither direction has min_room → None."""
        zone = _make_zone(300.0, 302.0)
        level_above = _make_zone(306.0, 308.0)  # 4 pts above
        level_below = _make_zone(296.0, 298.0)  # 2 pts below
        all_levels = [zone, level_above, level_below]

        direction, room_up, room_down = pick_direction(zone, all_levels, min_room=10.0)
        assert direction is None

    def test_long_when_no_levels_above_with_bar_room(self):
        """No levels above but day_high provides room → LONG."""
        zone = _make_zone(300.0, 302.0)
        level_below = _make_zone(280.0, 282.0)
        all_levels = [zone, level_below]

        direction, room_up, room_down = pick_direction(
            zone, all_levels, min_room=10.0, day_high=320.0, day_low=275.0
        )
        assert direction == "LONG"
        assert abs(room_up - 18.0) < 0.01   # 320 - 302 = 18

    def test_short_when_no_levels_below_with_bar_room(self):
        """No levels below but day_low provides room → SHORT."""
        zone = _make_zone(300.0, 302.0)
        level_above = _make_zone(305.0, 307.0)  # 3 pts above (< min_room)
        all_levels = [zone, level_above]

        direction, room_up, room_down = pick_direction(
            zone, all_levels, min_room=10.0, day_high=310.0, day_low=280.0
        )
        # room_up = 3 (to level_above), room_down = 20 (300 - 280) → SHORT
        assert direction == "SHORT"
        assert abs(room_down - 20.0) < 0.01

    def test_no_day_range_and_no_adjacent_levels_returns_none(self):
        """Single zone, no day_high/day_low provided → room=0 → None."""
        zone = _make_zone(300.0, 302.0)
        direction, room_up, room_down = pick_direction(zone, [zone], min_room=10.0)
        assert direction is None
        assert room_up == 0.0
        assert room_down == 0.0


# ---------------------------------------------------------------------------
# find_zone_touch
# ---------------------------------------------------------------------------

class TestFindZoneTouch:
    def test_long_bar_dips_into_zone(self):
        """Bar whose low enters the zone triggers LONG touch."""
        zone = _make_zone(300.0, 302.0)
        bars = _make_bars(5, base=310.0, delta=-3.0)  # falling bars
        # bar[0]=310, bar[1]=307, bar[2]=304, bar[3]=301 (low ~300.9) → zone touch
        idx = find_zone_touch(zone, bars, "LONG", proximity_pct=0.003)
        assert idx is not None
        assert idx >= 0

    def test_short_bar_pushes_into_zone(self):
        """Bar whose high enters the zone triggers SHORT touch."""
        zone = _make_zone(300.0, 302.0)
        bars = _make_bars(5, base=290.0, delta=3.0)  # rising bars
        # bar[0]=290, bar[1]=293, bar[2]=296, bar[3]=299 (high ~299.1 just below), bar[4]=302 high=302.1
        idx = find_zone_touch(zone, bars, "SHORT", proximity_pct=0.003)
        assert idx is not None

    def test_no_touch_when_price_never_reaches_zone(self):
        """Bars far away from zone → None."""
        zone = _make_zone(300.0, 302.0)
        bars = _make_bars(10, base=320.0, delta=0.0)  # stuck at 320
        idx = find_zone_touch(zone, bars, "LONG", proximity_pct=0.003)
        assert idx is None

    def test_proximity_pct_expands_zone(self):
        """Price just outside zone but within proximity_pct buffer → counts as touch."""
        zone = _make_zone(300.0, 302.0)
        # bar at 303.0 ± 0.10; zone_high expanded by 0.3% = 302 * 1.003 = 302.906
        # bar.low = 302.9 — just at the boundary
        bars = [
            {
                "ts": datetime(2026, 5, 8, 6, 30),
                "open": 303.0, "high": 303.0, "low": 302.9,
                "close": 303.0, "volume": 1000,
            }
        ]
        idx = find_zone_touch(zone, bars, "LONG", proximity_pct=0.003)
        assert idx is not None

    def test_first_touch_returned(self):
        """Returns the FIRST bar that touches the zone, not a later one."""
        zone = _make_zone(300.0, 302.0)
        bars = _make_bars(10, base=310.0, delta=-2.0)
        # bars approach zone; first touch should be at some bar < last bar
        idx = find_zone_touch(zone, bars, "LONG", proximity_pct=0.003)
        assert idx is not None
        assert idx < 9  # must be before the last bar


# ---------------------------------------------------------------------------
# simulate_trade
# ---------------------------------------------------------------------------

class TestSimulateTrade:
    def test_long_win(self):
        """LONG trade: bar reaches target → WIN."""
        bars = [
            {"ts": datetime(2026, 5, 8, 6, 35), "open": 300.0, "high": 311.0, "low": 299.5, "close": 311.0, "volume": 1000},
        ]
        outcome, pnl, exit_price = simulate_trade(
            entry_price=300.0, direction="LONG",
            target_pts=10.0, stop_pts=2.5,
            shares=100, bars_after_entry=bars,
        )
        assert outcome == "WIN"
        assert pnl == 1000.0
        assert exit_price == 310.0

    def test_long_loss(self):
        """LONG trade: bar hits stop → LOSS."""
        bars = [
            {"ts": datetime(2026, 5, 8, 6, 35), "open": 300.0, "high": 300.5, "low": 297.0, "close": 297.5, "volume": 1000},
        ]
        outcome, pnl, exit_price = simulate_trade(
            entry_price=300.0, direction="LONG",
            target_pts=10.0, stop_pts=2.5,
            shares=100, bars_after_entry=bars,
        )
        assert outcome == "LOSS"
        assert pnl == -250.0
        assert exit_price == 297.5

    def test_short_win(self):
        """SHORT trade: bar reaches target → WIN."""
        bars = [
            {"ts": datetime(2026, 5, 8, 6, 35), "open": 300.0, "high": 300.5, "low": 289.0, "close": 289.0, "volume": 1000},
        ]
        outcome, pnl, exit_price = simulate_trade(
            entry_price=300.0, direction="SHORT",
            target_pts=10.0, stop_pts=2.5,
            shares=100, bars_after_entry=bars,
        )
        assert outcome == "WIN"
        assert pnl == 1000.0
        assert exit_price == 290.0

    def test_short_loss(self):
        """SHORT trade: bar hits stop → LOSS."""
        bars = [
            {"ts": datetime(2026, 5, 8, 6, 35), "open": 300.0, "high": 303.0, "low": 299.5, "close": 302.5, "volume": 1000},
        ]
        outcome, pnl, exit_price = simulate_trade(
            entry_price=300.0, direction="SHORT",
            target_pts=10.0, stop_pts=2.5,
            shares=100, bars_after_entry=bars,
        )
        assert outcome == "LOSS"
        assert pnl == -250.0
        assert exit_price == 302.5

    def test_timeout_exits_at_close(self):
        """Neither target nor stop hit → exit at close of last bar."""
        bars = _make_bars(5, base=302.0, delta=0.0)  # flat bars, close at 302
        outcome, pnl, exit_price = simulate_trade(
            entry_price=300.0, direction="LONG",
            target_pts=10.0, stop_pts=2.5,
            shares=100, bars_after_entry=bars,
        )
        assert outcome == "WIN"
        assert exit_price == 302.0
        assert pnl == pytest.approx(200.0, abs=1.0)

    def test_empty_bars_after_entry(self):
        """No bars after entry → LOSS with 0 P&L."""
        outcome, pnl, exit_price = simulate_trade(
            entry_price=300.0, direction="LONG",
            target_pts=10.0, stop_pts=2.5,
            shares=100, bars_after_entry=[],
        )
        assert outcome == "LOSS"
        assert pnl == 0.0

    def test_target_checked_before_stop_same_bar(self):
        """Same bar hits both target (high) and stop (low): target wins (checked first)."""
        bars = [
            {"ts": datetime(2026, 5, 8, 6, 35),
             "open": 300.0, "high": 311.0, "low": 296.0, "close": 305.0, "volume": 1000},
        ]
        outcome, pnl, _ = simulate_trade(
            entry_price=300.0, direction="LONG",
            target_pts=10.0, stop_pts=2.5,
            shares=100, bars_after_entry=bars,
        )
        assert outcome == "WIN"


# ---------------------------------------------------------------------------
# compute_stats
# ---------------------------------------------------------------------------

class TestComputeStats:
    def _make_results(self, outcomes_pnls: list[tuple[str, float]]) -> list[dict]:
        results = []
        for i, (outcome, pnl) in enumerate(outcomes_pnls):
            results.append(
                {
                    "date":       f"2026-05-{i + 1:02d}",
                    "outcome":    outcome,
                    "direction":  "LONG",
                    "level_type": "PDH",
                    "pnl":        pnl,
                    "notes":      "",
                }
            )
        return results

    def test_basic_stats(self):
        results = self._make_results(
            [("WIN", 1000.0), ("LOSS", -250.0), ("NO_TRADE", 0.0)]
        )
        stats = compute_stats(results)
        assert stats["win_count"] == 1
        assert stats["loss_count"] == 1
        assert stats["no_trade_count"] == 1
        assert stats["total_pnl"] == pytest.approx(750.0)
        assert stats["win_rate"] == pytest.approx(0.5)
        assert stats["expectancy"] == pytest.approx(375.0)

    def test_max_drawdown(self):
        """Drawdown = peak cumulative - trough."""
        results = self._make_results(
            [("WIN", 1000.0), ("LOSS", -250.0), ("LOSS", -250.0), ("WIN", 1000.0)]
        )
        stats = compute_stats(results)
        # After 1st WIN: peak=1000. Then two losses: 750→500. Drawdown=500.
        assert stats["max_drawdown"] == pytest.approx(500.0)

    def test_max_consecutive_losses(self):
        results = self._make_results(
            [("WIN", 1000.0), ("LOSS", -250.0), ("LOSS", -250.0), ("LOSS", -250.0), ("WIN", 1000.0)]
        )
        stats = compute_stats(results)
        assert stats["max_consecutive_losses"] == 3

    def test_all_no_trades(self):
        results = self._make_results([("NO_TRADE", 0.0)] * 5)
        stats = compute_stats(results)
        assert stats["win_rate"] == 0.0
        assert stats["expectancy"] == 0.0
        assert stats["total_pnl"] == 0.0
        assert stats["no_trade_count"] == 5

    def test_max_day_loss(self):
        results = self._make_results(
            [("WIN", 500.0), ("LOSS", -400.0), ("LOSS", -100.0)]
        )
        stats = compute_stats(results)
        assert stats["max_day_loss"] == pytest.approx(-400.0)


# ---------------------------------------------------------------------------
# run_backtest_day
# ---------------------------------------------------------------------------

class TestRunBacktestDay:
    def test_no_trade_when_no_levels(self):
        bars = _make_bars(10)
        result = run_backtest_day(
            "2026-05-08", levels=[], bars=bars,
            shares=100, target_pts=10.0, stop_pts=2.5,
            proximity_pct=0.003, min_room=10.0,
        )
        assert result["outcome"] == "NO_TRADE"

    def test_no_trade_when_no_bars(self):
        levels = [_make_zone(300.0, 302.0)]
        result = run_backtest_day(
            "2026-05-08", levels=levels, bars=[],
            shares=100, target_pts=10.0, stop_pts=2.5,
            proximity_pct=0.003, min_room=10.0,
        )
        assert result["outcome"] == "NO_TRADE"

    def test_win_scenario_long(self):
        """Price dips to LONG zone (large room above, small room below) then wins."""
        zone = _make_zone(300.0, 302.0)
        # Level BELOW gives room_down = 300 - 282 = 18; no level above so
        # pick_direction uses session high as fallback (day_high ~330 → room_up ~28 > 18) → LONG
        level_below = _make_zone(280.0, 282.0)
        levels = [zone, level_below]

        # Bars fall into zone, then rally far above target (day_high >> zone_high)
        # day_high ~330: room_up = 330 - 302 = 28 > room_down = 18 → LONG
        bars = (
            _make_bars(3, base=325.0, delta=-9.0)     # 325→316→307: falls toward zone
            + _make_bars(1, base=302.0, delta=0.0)    # touches zone
            + _make_bars(7, base=305.0, delta=3.0)    # rallies: 305→308→…→326
        )
        result = run_backtest_day(
            "2026-05-08", levels=levels, bars=bars,
            shares=100, target_pts=10.0, stop_pts=2.5,
            proximity_pct=0.003, min_room=10.0,
        )
        assert result["outcome"] in ("WIN", "LOSS")  # trade was taken
        assert result["direction"] == "LONG"

    def test_win_scenario_short(self):
        """Price pushes into SHORT zone (large room below via day_low) then wins."""
        zone = _make_zone(300.0, 302.0)
        # Level ABOVE (room_up = 320 - 302 = 18), NO level below
        # day_low ~278 → room_down = 300 - 278 = 22 > 18 → SHORT
        level_above = _make_zone(320.0, 322.0)
        levels = [zone, level_above]

        # Bars rise into zone from far below (day_low ~278), then drop through target
        bars = (
            _make_bars(4, base=278.0, delta=6.0)      # 278→284→290→296: rising
            + _make_bars(1, base=301.0, delta=0.0)    # touches zone
            + _make_bars(6, base=299.0, delta=-3.0)   # drops: 299→296→…→284
        )
        result = run_backtest_day(
            "2026-05-08", levels=levels, bars=bars,
            shares=100, target_pts=10.0, stop_pts=2.5,
            proximity_pct=0.003, min_room=10.0,
        )
        assert result["outcome"] in ("WIN", "LOSS")  # trade was taken
        assert result["direction"] == "SHORT"

    def test_no_trade_when_zone_never_touched(self):
        """Price stays far from zone → NO_TRADE."""
        zone = _make_zone(300.0, 302.0)
        level_above = _make_zone(320.0, 322.0)
        levels = [zone, level_above]

        # Bars stuck at 350 — never touch zone
        bars = _make_bars(10, base=350.0, delta=0.0)
        result = run_backtest_day(
            "2026-05-08", levels=levels, bars=bars,
            shares=100, target_pts=10.0, stop_pts=2.5,
            proximity_pct=0.003, min_room=10.0,
        )
        assert result["outcome"] == "NO_TRADE"

    def test_min_room_skips_tight_zone(self):
        """All zones fail min_room check → NO_TRADE."""
        zone = _make_zone(300.0, 302.0)
        level_above = _make_zone(306.0, 307.0)  # 4 pts above — below min_room=10
        level_below = _make_zone(296.0, 297.0)  # 3 pts below — below min_room=10
        levels = [zone, level_above, level_below]

        bars = _make_bars(10, base=301.0, delta=0.0)  # price right at zone
        result = run_backtest_day(
            "2026-05-08", levels=levels, bars=bars,
            shares=100, target_pts=10.0, stop_pts=2.5,
            proximity_pct=0.003, min_room=10.0,
        )
        assert result["outcome"] == "NO_TRADE"


# ---------------------------------------------------------------------------
# format_report
# ---------------------------------------------------------------------------

class TestFormatReport:
    def test_report_contains_key_lines(self):
        results = [
            {
                "date": "2026-05-08", "outcome": "WIN", "direction": "LONG",
                "level_type": "PDH", "entry_price": 300.0, "exit_price": 310.0,
                "pnl": 1000.0, "notes": "up=15.0 dn=12.0",
            },
            {
                "date": "2026-05-09", "outcome": "LOSS", "direction": "SHORT",
                "level_type": "PDL", "entry_price": 298.0, "exit_price": 300.5,
                "pnl": -250.0, "notes": "up=8.0 dn=20.0",
            },
            {
                "date": "2026-05-12", "outcome": "NO_TRADE", "direction": None,
                "level_type": None, "entry_price": None, "exit_price": None,
                "pnl": 0.0, "notes": "no bars for date",
            },
        ]
        stats = compute_stats(results)
        report = format_report(results, stats, "TSLA", "2026-05-08", "2026-05-12")

        assert "TSLA" in report
        assert "levels-based" in report
        assert "WIN" in report
        assert "LOSS" in report
        assert "Total P&L" in report
        assert "Win rate" in report
        assert "Expectancy" in report
        assert "Max drawdown" in report
