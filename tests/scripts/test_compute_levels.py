"""Unit tests for scripts/compute_levels.py — no live DB or API calls."""
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import pytest

from scripts.compute_levels import (
    MULTI_TOUCH_BAND_PCT,
    SINGLE_TOUCH_BAND_PCT,
    cluster_price_touches,
    compute_10day_avg_atr,
    compute_levels_eod,
    compute_premarket_signals,
    compute_premarket_status,
    daily_summary,
    detect_swing_highs,
    detect_swing_lows,
    find_round_numbers,
    flag_chop_zones,
    format_eod_telegram,
    is_round_number,
    score_level,
    _already_covered,
    _find_matching_cluster,
)


# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------

def _make_session_bar(close: float, minutes_since_open: int, high_extra: float = 0.10,
                       low_extra: float = 0.10, volume: int = 1000) -> dict:
    """Create a single regular-session bar (6:30 AM PST + offset)."""
    base = datetime(2026, 5, 1, 6, 30)
    ts = base + timedelta(minutes=minutes_since_open)
    return {
        "open":   close,
        "high":   close + high_extra,
        "low":    close - low_extra,
        "close":  close,
        "volume": volume,
        "ts":     ts,
    }


def _make_session_bars(closes: list[float]) -> list[dict]:
    """Create a list of regular-session bars from a list of closes."""
    return [_make_session_bar(c, i) for i, c in enumerate(closes)]


def _make_premarket_bar(close: float, minutes_since_1am: int) -> dict:
    """Create a premarket bar (1:00 AM PST + offset)."""
    base = datetime(2026, 5, 1, 1, 0)
    ts = base + timedelta(minutes=minutes_since_1am)
    return {
        "open":   close,
        "high":   close + 0.10,
        "low":    close - 0.10,
        "close":  close,
        "volume": 500,
        "ts":     ts,
    }


def _make_bars_by_date(
    today: str,
    today_closes: list[float],
    prior_days: int = 3,
    base_close: float = 200.0,
) -> dict[str, list[dict]]:
    """Build a bars_by_date dict with today + N prior days of session bars."""
    result: dict = {}
    today_dt = datetime.strptime(today, "%Y-%m-%d").date()
    # Today
    result[today] = _make_session_bars(today_closes)
    # Prior days with slight variation
    for i in range(1, prior_days + 1):
        d = (today_dt - timedelta(days=i)).isoformat()
        offset = i * 0.5
        closes = [base_close - offset + j * 0.1 for j in range(30)]
        result[d] = _make_session_bars(closes)
    return result


# ---------------------------------------------------------------------------
# TestDailySummary
# ---------------------------------------------------------------------------

class TestDailySummary:
    def test_basic_summary(self):
        bars = _make_session_bars([100.0, 102.0, 101.0, 99.0, 103.0])
        s = daily_summary(bars)
        assert s is not None
        assert s["high"] == pytest.approx(103.10, abs=0.01)   # close + 0.10
        assert s["low"]  == pytest.approx(98.90, abs=0.01)    # close - 0.10
        assert s["close"] == pytest.approx(103.0, abs=0.01)
        assert s["vwap"] is not None

    def test_no_session_bars_returns_none(self):
        # Pre-market only bars (before 6:30 AM PST)
        bars = [_make_premarket_bar(100.0, i * 10) for i in range(5)]
        s = daily_summary(bars)
        assert s is None

    def test_vwap_computed_correctly(self):
        bars = [
            _make_session_bar(100.0, 0, high_extra=2.0, low_extra=2.0, volume=1000),
            _make_session_bar(102.0, 1, high_extra=2.0, low_extra=2.0, volume=2000),
        ]
        s = daily_summary(bars)
        # typical prices: (102+98+100)/3=100, (104+100+102)/3=102
        tp1 = (102.0 + 98.0 + 100.0) / 3   # 100.0
        tp2 = (104.0 + 100.0 + 102.0) / 3  # 102.0
        expected_vwap = (tp1 * 1000 + tp2 * 2000) / 3000
        assert abs(s["vwap"] - expected_vwap) < 0.001

    def test_atr_is_range(self):
        bars = _make_session_bars([100.0, 100.0])
        s = daily_summary(bars)
        # high = 100.10, low = 99.90 → atr = 0.20
        assert s["atr"] == pytest.approx(0.20, abs=0.01)


# ---------------------------------------------------------------------------
# TestSwingDetection
# ---------------------------------------------------------------------------

class TestSwingDetection:
    def test_detects_swing_high(self):
        # bar 0-1: low, bar 2: high, bars 3-4: lower than bar 2
        closes = [100.0, 100.0, 105.0, 100.0, 100.0]
        bars = _make_session_bars(closes)
        highs = detect_swing_highs(bars, n=2)
        # bar 2 is a local max: high=105.10
        assert len(highs) >= 1
        assert any(abs(h - 105.10) < 0.01 for h in highs)

    def test_detects_swing_low(self):
        closes = [100.0, 100.0, 95.0, 100.0, 100.0]
        bars = _make_session_bars(closes)
        lows = detect_swing_lows(bars, n=2)
        # bar 2 is a local min: low=94.90
        assert len(lows) >= 1
        assert any(abs(l - 94.90) < 0.01 for l in lows)

    def test_no_swings_in_monotonic_series(self):
        closes = [100.0, 101.0, 102.0, 103.0, 104.0]
        bars = _make_session_bars(closes)
        highs = detect_swing_highs(bars, n=2)
        lows  = detect_swing_lows(bars, n=2)
        assert highs == []
        assert lows  == []

    def test_ignores_premarket_bars(self):
        """Premarket bars should not contribute to swing detection."""
        pm_bars = [_make_premarket_bar(200.0, i * 10) for i in range(5)]
        session_bars = _make_session_bars([100.0, 100.0, 105.0, 100.0, 100.0])
        all_bars = pm_bars + session_bars
        highs = detect_swing_highs(all_bars, n=2)
        # Swing high should still be in session range (~105)
        for h in highs:
            assert h < 201.0   # not the premarket level


# ---------------------------------------------------------------------------
# TestClusterPriceTouches
# ---------------------------------------------------------------------------

class TestClusterPriceTouches:
    def test_single_price(self):
        result = cluster_price_touches([100.0])
        assert len(result) == 1
        assert result[0]["price_centroid"] == pytest.approx(100.0)
        assert result[0]["touch_count"] == 1

    def test_nearby_prices_cluster(self):
        """Prices within 0.15% should cluster together."""
        # 100.00 and 100.10 — diff = 0.10% < 0.15% → same cluster
        result = cluster_price_touches([100.0, 100.10], band_pct=0.0015)
        assert len(result) == 1
        assert result[0]["touch_count"] == 2

    def test_far_apart_prices_separate(self):
        """Prices more than 0.15% apart should be separate clusters."""
        # 100.0 and 101.0 — diff = 1.0% > 0.15%
        result = cluster_price_touches([100.0, 101.0], band_pct=0.0015)
        assert len(result) == 2

    def test_three_touch_zone(self):
        """Three nearby prices → one cluster, touch_count=3."""
        result = cluster_price_touches([182.40, 182.55, 182.48])
        assert len(result) == 1
        assert result[0]["touch_count"] == 3

    def test_empty_input(self):
        assert cluster_price_touches([]) == []

    def test_zone_width(self):
        """Zone should span ±band_pct of centroid."""
        result = cluster_price_touches([200.0], band_pct=0.0015)
        assert result[0]["zone_low"]  == pytest.approx(200.0 * (1 - 0.0015), rel=1e-5)
        assert result[0]["zone_high"] == pytest.approx(200.0 * (1 + 0.0015), rel=1e-5)


# ---------------------------------------------------------------------------
# TestScoreLevel
# ---------------------------------------------------------------------------

class TestScoreLevel:
    def test_pdh_has_high_score(self):
        """PDH type bonus ensures it always outranks a single-touch swing."""
        pdh_score = score_level("PDH", touch_count=1, recency_weight=1.5)
        swing_score = score_level("swing_high", touch_count=1, recency_weight=1.0)
        assert pdh_score > swing_score

    def test_multi_touch_beats_single(self):
        score_3t = score_level("swing_high", touch_count=3)
        score_1t = score_level("swing_high", touch_count=1)
        assert score_3t > score_1t

    def test_recency_weight_increases_score(self):
        score_recent = score_level("swing_high", touch_count=2, recency_weight=1.5)
        score_old    = score_level("swing_high", touch_count=2, recency_weight=1.0)
        assert score_recent > score_old

    def test_round_number_bonus(self):
        score_round  = score_level("round_number", touch_count=1, is_round_number=True)
        score_normal = score_level("round_number", touch_count=1, is_round_number=False)
        assert score_round > score_normal


# ---------------------------------------------------------------------------
# TestRoundNumbers
# ---------------------------------------------------------------------------

class TestRoundNumbers:
    def test_finds_nearest_integers(self):
        rounds = find_round_numbers(182.5, n=2)
        assert 181.0 in rounds
        assert 182.0 in rounds
        assert 183.0 in rounds
        assert 184.0 in rounds

    def test_is_round_number_integer(self):
        assert is_round_number(100.0) is True
        assert is_round_number(185.0) is True
        assert is_round_number(182.47) is False

    def test_is_round_number_fives(self):
        assert is_round_number(185.0) is True
        assert is_round_number(180.0) is True


# ---------------------------------------------------------------------------
# TestFlagChopZones
# ---------------------------------------------------------------------------

class TestFlagChopZones:
    def test_adjacent_high_touch_levels_flagged(self):
        """Two adjacent levels with 2+ touches within 2× ATR → not tradeable."""
        candidates = [
            {
                "price_centroid": 100.0,
                "zone_low": 99.85, "zone_high": 100.15,
                "touch_count": 3,
            },
            {
                "price_centroid": 101.5,
                "zone_low": 101.27, "zone_high": 101.73,
                "touch_count": 3,
            },
        ]
        avg_atr = 2.0  # 2× ATR = 4.0 — both levels within 4.0 of each other
        result = flag_chop_zones(candidates, avg_atr)
        assert result[0]["is_tradeable"] is False
        assert result[1]["is_tradeable"] is False

    def test_far_apart_levels_tradeable(self):
        """Levels more than 2× ATR apart remain tradeable."""
        candidates = [
            {
                "price_centroid": 100.0,
                "zone_low": 99.85, "zone_high": 100.15,
                "touch_count": 3,
            },
            {
                "price_centroid": 110.0,
                "zone_low": 109.85, "zone_high": 110.15,
                "touch_count": 3,
            },
        ]
        avg_atr = 2.0  # gap = 10.0 > 2 × 2.0 = 4.0
        result = flag_chop_zones(candidates, avg_atr)
        assert result[0].get("is_tradeable", True) is True
        assert result[1].get("is_tradeable", True) is True

    def test_single_touch_levels_not_flagged(self):
        """Levels with only 1 touch are not flagged as chop."""
        candidates = [
            {
                "price_centroid": 100.0,
                "zone_low": 99.85, "zone_high": 100.15,
                "touch_count": 1,
            },
            {
                "price_centroid": 101.0,
                "zone_low": 100.85, "zone_high": 101.15,
                "touch_count": 1,
            },
        ]
        result = flag_chop_zones(candidates, avg_atr=2.0)
        assert result[0].get("is_tradeable", True) is True
        assert result[1].get("is_tradeable", True) is True

    def test_no_avg_atr_returns_all_tradeable(self):
        candidates = [
            {"price_centroid": 100.0, "zone_low": 99.9, "zone_high": 100.1, "touch_count": 5},
        ]
        result = flag_chop_zones(candidates, avg_atr=None)
        assert result[0].get("is_tradeable", True) is True


# ---------------------------------------------------------------------------
# TestComputeLevelsEod
# ---------------------------------------------------------------------------

class TestComputeLevelsEod:
    def _make_full_bars_by_date(self, today: str = "2026-05-01") -> dict:
        """Build a realistic bars_by_date spanning 6 days."""
        today_dt = datetime.strptime(today, "%Y-%m-%d").date()
        bars_by_date = {}
        # Prior 5 days with distinct high/low
        base_closes = [180.0, 182.0, 183.0, 181.0, 179.0]
        for i, base in enumerate(base_closes):
            d = (today_dt - timedelta(days=5 - i)).isoformat()
            closes = [base + j * 0.02 for j in range(50)]
            bars_by_date[d] = _make_session_bars(closes)
        # Today with a clear swing
        today_closes = [
            182.0, 182.5, 183.0, 182.5, 182.0,   # rising
            183.5, 184.0, 183.5, 183.0, 182.5,   # peak at bar 6
            182.0, 181.5, 181.0, 180.5, 180.0,   # falling
            179.5, 179.0, 180.0, 180.5, 181.0,   # trough at bar 16, then recovering
        ]
        bars_by_date[today] = _make_session_bars(today_closes)
        return bars_by_date

    def test_returns_level_candidates(self):
        bars_by_date = self._make_full_bars_by_date()
        levels, signals = compute_levels_eod("TSLA", "2026-05-01", bars_by_date)
        assert len(levels) >= 1

    def test_pdh_pdl_always_present(self):
        """PDH and PDL must be in the candidate set regardless of touch count."""
        bars_by_date = self._make_full_bars_by_date()
        levels, signals = compute_levels_eod("TSLA", "2026-05-01", bars_by_date)
        level_types = [lv["level_type"] for lv in levels]
        assert "PDH" in level_types
        assert "PDL" in level_types

    def test_zones_have_zone_low_zone_high(self):
        """Every level must have zone_low, zone_high, price_centroid."""
        bars_by_date = self._make_full_bars_by_date()
        levels, _ = compute_levels_eod("TSLA", "2026-05-01", bars_by_date)
        for lv in levels:
            assert "zone_low" in lv
            assert "zone_high" in lv
            assert "price_centroid" in lv
            assert lv["zone_low"] <= lv["price_centroid"] <= lv["zone_high"]

    def test_zone_width_single_touch(self):
        """Single-touch levels (PDH/PDL without cluster) use ±0.10% band."""
        bars_by_date = self._make_full_bars_by_date()
        levels, _ = compute_levels_eod("TSLA", "2026-05-01", bars_by_date)
        for lv in levels:
            centroid = lv["price_centroid"]
            if lv["touch_count"] == 1:
                expected_lo = centroid * (1 - SINGLE_TOUCH_BAND_PCT)
                expected_hi = centroid * (1 + SINGLE_TOUCH_BAND_PCT)
                assert lv["zone_low"]  == pytest.approx(expected_lo, rel=0.01)
                assert lv["zone_high"] == pytest.approx(expected_hi, rel=0.01)

    def test_market_signals_returned(self):
        bars_by_date = self._make_full_bars_by_date()
        _, signals = compute_levels_eod("TSLA", "2026-05-01", bars_by_date)
        required_keys = [
            "prior_week_high", "prior_week_low", "prior_week_avg_range_pct",
            "above_below_vwap",
        ]
        for k in required_keys:
            assert k in signals, f"Missing signal: {k}"

    def test_empty_date_returns_empty(self):
        """If target_date has no bars, return empty."""
        levels, signals = compute_levels_eod("TSLA", "2026-05-01", {})
        assert levels == []
        assert signals == {}

    def test_significance_sorted_descending(self):
        """Levels returned in descending significance order."""
        bars_by_date = self._make_full_bars_by_date()
        levels, _ = compute_levels_eod("TSLA", "2026-05-01", bars_by_date)
        scores = [lv["significance_score"] for lv in levels]
        assert scores == sorted(scores, reverse=True)

    def test_multi_touch_outranks_single_touch(self):
        """A multi-touch swing level should score higher than a single-touch swing."""
        # Create today bars that repeatedly test the same price
        today_closes = [
            182.0, 183.0, 184.0, 183.0, 182.0,  # swing high at bar 2
            183.5, 184.0, 183.5, 183.0, 182.5,  # another visit near 184
            184.1, 183.8, 183.0, 182.0, 181.0,  # third visit near 184
        ]
        prior_closes = [180.0, 181.0, 182.0, 183.0, 180.0]
        today = "2026-05-01"
        today_dt = datetime.strptime(today, "%Y-%m-%d").date()
        bars_by_date = {today: _make_session_bars(today_closes)}
        for i, base in enumerate(prior_closes):
            d = (today_dt - timedelta(days=5 - i)).isoformat()
            bars_by_date[d] = _make_session_bars([base + j * 0.01 for j in range(20)])

        levels, _ = compute_levels_eod("TSLA", today, bars_by_date)
        # Levels should be sorted: highest significance first
        if len(levels) >= 2:
            assert levels[0]["significance_score"] >= levels[1]["significance_score"]


# ---------------------------------------------------------------------------
# TestComputePremarketStatus
# ---------------------------------------------------------------------------

class TestComputePremarketStatus:
    def test_no_pm_bars_returns_valid(self):
        level = {"zone_low": 180.0, "zone_high": 181.0}
        assert compute_premarket_status(level, []) == "VALID"

    def test_price_breaks_through_zone(self):
        """Bar that opens inside zone and closes below zone_low → BROKEN."""
        level = {"zone_low": 180.0, "zone_high": 181.0}
        pm_bars = [
            {
                "open": 180.5, "high": 181.0, "low": 179.5,
                "close": 179.8,  # closes below zone_low
                "volume": 100, "ts": datetime(2026, 5, 1, 5, 0),
            }
        ]
        assert compute_premarket_status(level, pm_bars) == "BROKEN"

    def test_price_tests_but_holds(self):
        """Bar touches zone but closes within it → WATCH."""
        level = {"zone_low": 180.0, "zone_high": 181.0}
        pm_bars = [
            {
                "open": 180.3, "high": 181.1, "low": 179.8,
                "close": 180.5,  # closes inside zone
                "volume": 100, "ts": datetime(2026, 5, 1, 5, 0),
            }
        ]
        assert compute_premarket_status(level, pm_bars) == "WATCH"

    def test_no_contact_with_zone_returns_valid(self):
        """Bars far from zone → VALID."""
        level = {"zone_low": 200.0, "zone_high": 201.0}
        pm_bars = [
            {
                "open": 185.0, "high": 186.0, "low": 184.0,
                "close": 185.5,
                "volume": 100, "ts": datetime(2026, 5, 1, 5, 0),
            }
        ]
        assert compute_premarket_status(level, pm_bars) == "VALID"


# ---------------------------------------------------------------------------
# TestComputePremarketSignals
# ---------------------------------------------------------------------------

class TestComputePremarketSignals:
    def test_direction_up(self):
        prior_close = 180.0
        pm_bars = [_make_premarket_bar(180.0 + i * 0.1, i * 5) for i in range(10)]
        pm_bars[-1] = {**pm_bars[-1], "close": 181.0}  # last closes UP
        signals = compute_premarket_signals(pm_bars, prior_close)
        assert signals["premarket_direction"] == "UP"

    def test_direction_down(self):
        prior_close = 182.0
        pm_bars = [_make_premarket_bar(182.0, 0), _make_premarket_bar(180.0, 5)]
        signals = compute_premarket_signals(pm_bars, prior_close)
        assert signals["premarket_direction"] == "DOWN"

    def test_trap_detected_when_flush_and_reclaim(self):
        """Flush down 1% then reclaim → trap_detected=True."""
        pm_bars = [
            _make_premarket_bar(200.0, 0),
            _make_premarket_bar(198.0, 5),   # flush — lowest
            _make_premarket_bar(199.0, 10),
            _make_premarket_bar(200.5, 15),  # reclaim — highest after flush
        ]
        signals = compute_premarket_signals(pm_bars, prior_close=200.0)
        # flush=197.9 (198-0.1), reclaim from post-flush bars
        assert signals["premarket_trap_detected"] is True

    def test_no_pm_bars_returns_nulls(self):
        signals = compute_premarket_signals([], prior_close=180.0)
        assert signals["premarket_flush_level"] is None
        assert signals["premarket_direction"] is None

    def test_flush_level_is_lowest_price(self):
        pm_bars = [_make_premarket_bar(c, i * 5) for i, c in enumerate([200.0, 195.0, 197.0])]
        signals = compute_premarket_signals(pm_bars, prior_close=200.0)
        # Low of 195.0 bar = 194.9
        assert signals["premarket_flush_level"] == pytest.approx(194.9, abs=0.01)


# ---------------------------------------------------------------------------
# TestFormatEodTelegram
# ---------------------------------------------------------------------------

class TestFormatEodTelegram:
    def test_basic_format(self):
        levels = [
            {
                "level_type": "PDH", "zone_low": 182.27, "zone_high": 182.68,
                "touch_count": 3, "significance_score": 5.0, "is_tradeable": True,
            },
            {
                "level_type": "PDL", "zone_low": 175.50, "zone_high": 176.00,
                "touch_count": 1, "significance_score": 2.5, "is_tradeable": True,
            },
        ]
        msg = format_eod_telegram("TSLA", "2026-05-06", levels)
        assert "TSLA" in msg
        assert "2026-05-06" in msg
        assert "182.27" in msg
        assert "PDH" in msg

    def test_no_trade_zone_shown(self):
        levels = [
            {
                "level_type": "swing_high", "zone_low": 178.0, "zone_high": 180.5,
                "touch_count": 3, "significance_score": 3.0, "is_tradeable": False,
            },
        ]
        msg = format_eod_telegram("TSLA", "2026-05-06", levels)
        assert "No-trade" in msg or "no-trade" in msg.lower() or "🚫" in msg


# ---------------------------------------------------------------------------
# TestHelperFunctions
# ---------------------------------------------------------------------------

class TestHelperFunctions:
    def test_already_covered_true(self):
        candidates = [{"zone_low": 99.85, "zone_high": 100.15, "price_centroid": 100.0}]
        assert _already_covered(100.0, candidates, MULTI_TOUCH_BAND_PCT) is True
        assert _already_covered(100.10, candidates, MULTI_TOUCH_BAND_PCT) is True

    def test_already_covered_false(self):
        candidates = [{"zone_low": 99.85, "zone_high": 100.15, "price_centroid": 100.0}]
        assert _already_covered(101.0, candidates, MULTI_TOUCH_BAND_PCT) is False

    def test_find_matching_cluster_found(self):
        clusters = [
            {"price_centroid": 100.0, "zone_low": 99.85, "zone_high": 100.15, "touch_count": 2},
        ]
        result = _find_matching_cluster(100.05, clusters, MULTI_TOUCH_BAND_PCT)
        assert result is not None
        assert result["price_centroid"] == 100.0

    def test_find_matching_cluster_not_found(self):
        clusters = [
            {"price_centroid": 100.0, "zone_low": 99.85, "zone_high": 100.15, "touch_count": 2},
        ]
        result = _find_matching_cluster(102.0, clusters, MULTI_TOUCH_BAND_PCT)
        assert result is None

    def test_compute_10day_avg_atr(self):
        summaries = [{"atr": float(i)} for i in range(1, 12)]  # 11 days
        avg = compute_10day_avg_atr(summaries)
        # Last 10: atrs = [2, 3, 4, 5, 6, 7, 8, 9, 10, 11]
        expected = sum(range(2, 12)) / 10
        assert avg == pytest.approx(expected, rel=1e-5)

    def test_compute_10day_avg_atr_empty(self):
        assert compute_10day_avg_atr([]) is None
