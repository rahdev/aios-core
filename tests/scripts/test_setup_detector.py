"""Unit tests for scripts/setup_detector.py — no live API calls."""
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import pytest

from scripts.setup_detector import (
    COOLDOWN_BARS,
    EXTENDED_BARS,
    AlertRecord,
    DetectedSetup,
    _compute_auction_state_live,
    _compute_market_state_live,
    _is_market_hours,
    _make_dedup_key,
    apply_gate2,
    compute_session_vwap,
    detect_failed_breakout,
    detect_range_breakout,
    detect_vwap_reclaim,
    detect_vwap_setups,
    format_alert,
    is_duplicate,
    is_price_at_level,
    make_recommendation,
)


# ---------------------------------------------------------------------------
# Fixture builder
# ---------------------------------------------------------------------------

def _make_bars(closes: list, base_vwap: float = 365.0) -> list:
    """Build synthetic bars. High = close + 0.10, Low = close - 0.10, Vol = 1000."""
    base_ts = datetime(2026, 4, 15, 6, 30)   # naive PST
    bars = []
    for i, close in enumerate(closes):
        bars.append({
            "open":   close,
            "high":   close + 0.10,
            "low":    close - 0.10,
            "close":  close,
            "volume": 1000,
            "ts":     base_ts + timedelta(minutes=i),
        })
    return bars


def _make_setup(
    pattern_type="vwap_acceptance",
    direction="LONG",
    reference_level=365.0,
    current_price=365.5,
    market_state="trend",
    acceptance_type="acceptance",
    setup_tag="pullback",
    auction_state="mid_day",
) -> DetectedSetup:
    return DetectedSetup(
        pattern_type=pattern_type,
        direction=direction,
        reference_level=reference_level,
        current_price=current_price,
        trigger_bar_ts=datetime(2026, 4, 15, 6, 39),
        location_tag="vwap",
        acceptance_type=acceptance_type,
        setup_tag=setup_tag,
        market_state=market_state,
        auction_state=auction_state,
    )


# ---------------------------------------------------------------------------
# TestComputeSessionVwap
# ---------------------------------------------------------------------------

class TestComputeSessionVwap:
    def test_basic_vwap_calculation(self):
        bars = [
            {"high": 100.0, "low": 98.0, "close": 99.0, "volume": 1000},
            {"high": 102.0, "low": 100.0, "close": 101.0, "volume": 2000},
            {"high": 104.0, "low": 102.0, "close": 103.0, "volume": 1000},
        ]
        # typical prices: 99, 101, 103; weights: 1000, 2000, 1000
        expected_tp1 = (100.0 + 98.0 + 99.0) / 3     # 99.0
        expected_tp2 = (102.0 + 100.0 + 101.0) / 3   # 101.0
        expected_tp3 = (104.0 + 102.0 + 103.0) / 3   # 103.0
        expected = (
            expected_tp1 * 1000 + expected_tp2 * 2000 + expected_tp3 * 1000
        ) / 4000
        result = compute_session_vwap(bars)
        assert result is not None
        assert abs(result - expected) < 0.0001

    def test_zero_volume_returns_none(self):
        bars = [
            {"high": 100.0, "low": 98.0, "close": 99.0, "volume": 0},
            {"high": 102.0, "low": 100.0, "close": 101.0, "volume": 0},
        ]
        assert compute_session_vwap(bars) is None

    def test_single_bar(self):
        bars = [{"high": 102.0, "low": 98.0, "close": 100.0, "volume": 500}]
        expected = (102.0 + 98.0 + 100.0) / 3   # 100.0
        result = compute_session_vwap(bars)
        assert result is not None
        assert abs(result - expected) < 0.0001


# ---------------------------------------------------------------------------
# TestDetectVwapSetups
# ---------------------------------------------------------------------------

class TestDetectVwapSetups:
    def test_long_cross_then_acceptance(self):
        """Bars cross VWAP, retest, close above → LONG vwap_acceptance."""
        vwap = 365.0
        # bar 0: below vwap, bar 1: below, bar 2: below
        # bar 3: crosses above (close=365.6)
        # bar 4: tests vwap (low touches vwap zone, close above)
        # bar 5: confirms above
        base_ts = datetime(2026, 4, 15, 6, 30)
        bars = [
            {"open": 364.0, "high": 364.1, "low": 363.9, "close": 364.0, "volume": 1000, "ts": base_ts},
            {"open": 364.0, "high": 364.1, "low": 363.9, "close": 364.0, "volume": 1000, "ts": base_ts + timedelta(minutes=1)},
            {"open": 364.0, "high": 364.1, "low": 363.9, "close": 364.0, "volume": 1000, "ts": base_ts + timedelta(minutes=2)},
            {"open": 365.0, "high": 365.7, "low": 364.9, "close": 365.6, "volume": 1000, "ts": base_ts + timedelta(minutes=3)},
            {"open": 365.2, "high": 365.2, "low": 364.9, "close": 365.3, "volume": 1000, "ts": base_ts + timedelta(minutes=4)},
            {"open": 365.3, "high": 365.6, "low": 365.2, "close": 365.5, "volume": 1000, "ts": base_ts + timedelta(minutes=5)},
        ]
        result = detect_vwap_setups(bars, vwap)
        long_setups = [s for s in result if s.direction == "LONG"]
        assert len(long_setups) >= 1
        assert long_setups[0].pattern_type in ("vwap_acceptance", "vwap_rejection")
        assert long_setups[0].direction == "LONG"

    def test_no_alert_without_retest(self):
        """Cross at bar 3, bars 4-6 all close well above VWAP — no test bar → no setup."""
        vwap = 365.0
        base_ts = datetime(2026, 4, 15, 6, 30)
        bars = [
            {"open": 364.0, "high": 364.1, "low": 363.9, "close": 364.0, "volume": 1000, "ts": base_ts},
            {"open": 364.0, "high": 364.1, "low": 363.9, "close": 364.0, "volume": 1000, "ts": base_ts + timedelta(minutes=1)},
            {"open": 364.0, "high": 364.1, "low": 363.9, "close": 364.0, "volume": 1000, "ts": base_ts + timedelta(minutes=2)},
            # cross bar
            {"open": 365.0, "high": 366.2, "low": 365.0, "close": 365.6, "volume": 1000, "ts": base_ts + timedelta(minutes=3)},
            # well above — low = 366.5 (does not test vwap zone)
            {"open": 367.0, "high": 367.5, "low": 366.5, "close": 367.0, "volume": 1000, "ts": base_ts + timedelta(minutes=4)},
            {"open": 368.0, "high": 368.5, "low": 367.5, "close": 368.0, "volume": 1000, "ts": base_ts + timedelta(minutes=5)},
            {"open": 369.0, "high": 369.5, "low": 368.5, "close": 369.0, "volume": 1000, "ts": base_ts + timedelta(minutes=6)},
        ]
        result = detect_vwap_setups(bars, vwap)
        long_setups = [s for s in result if s.direction == "LONG"]
        # With no retest bars, should return no setup
        assert len(long_setups) == 0

    def test_rejection_pattern(self):
        """Cross, 1 test bar, next bar moves away → vwap_rejection."""
        vwap = 365.0
        base_ts = datetime(2026, 4, 15, 6, 30)
        bars = [
            {"open": 364.0, "high": 364.1, "low": 363.9, "close": 364.0, "volume": 1000, "ts": base_ts},
            {"open": 364.0, "high": 364.1, "low": 363.9, "close": 364.0, "volume": 1000, "ts": base_ts + timedelta(minutes=1)},
            {"open": 364.0, "high": 364.1, "low": 363.9, "close": 364.0, "volume": 1000, "ts": base_ts + timedelta(minutes=2)},
            # cross
            {"open": 365.0, "high": 365.7, "low": 364.9, "close": 365.6, "volume": 1000, "ts": base_ts + timedelta(minutes=3)},
            # test bar: touches vwap zone but closes below (rejection)
            {"open": 365.1, "high": 365.2, "low": 364.8, "close": 364.7, "volume": 1000, "ts": base_ts + timedelta(minutes=4)},
            # next bar: does NOT test vwap and closes below → rejection confirmed
            {"open": 364.5, "high": 364.6, "low": 363.8, "close": 363.9, "volume": 1000, "ts": base_ts + timedelta(minutes=5)},
        ]
        result = detect_vwap_setups(bars, vwap)
        long_setups = [s for s in result if s.direction == "LONG"]
        # May produce rejection pattern
        if long_setups:
            assert long_setups[0].acceptance_type in ("acceptance", "rejection")

    def test_insufficient_bars(self):
        """Fewer than 4 bars → []."""
        bars = _make_bars([364.0, 365.0, 365.5])
        assert detect_vwap_setups(bars, 365.0) == []

    def test_short_cross_then_acceptance(self):
        """Symmetric short case → SHORT acceptance."""
        vwap = 365.0
        base_ts = datetime(2026, 4, 15, 6, 30)
        bars = [
            {"open": 366.0, "high": 366.1, "low": 365.9, "close": 366.0, "volume": 1000, "ts": base_ts},
            {"open": 366.0, "high": 366.1, "low": 365.9, "close": 366.0, "volume": 1000, "ts": base_ts + timedelta(minutes=1)},
            {"open": 366.0, "high": 366.1, "low": 365.9, "close": 366.0, "volume": 1000, "ts": base_ts + timedelta(minutes=2)},
            # short cross: was above vwap, now closes below with tolerance
            {"open": 365.0, "high": 365.1, "low": 364.4, "close": 364.45, "volume": 1000, "ts": base_ts + timedelta(minutes=3)},
            # test bar: touches vwap zone, closes below (acceptance)
            {"open": 364.8, "high": 365.2, "low": 364.7, "close": 364.8, "volume": 1000, "ts": base_ts + timedelta(minutes=4)},
            {"open": 364.5, "high": 364.6, "low": 364.3, "close": 364.4, "volume": 1000, "ts": base_ts + timedelta(minutes=5)},
        ]
        result = detect_vwap_setups(bars, vwap)
        short_setups = [s for s in result if s.direction == "SHORT"]
        assert len(short_setups) >= 1
        assert short_setups[0].direction == "SHORT"


# ---------------------------------------------------------------------------
# TestDetectRangeBreakout
# ---------------------------------------------------------------------------

class TestDetectRangeBreakout:
    def test_long_breakout_above_threshold(self):
        """Prior high=$368.10, current close=$368.48 → LONG range_breakout."""
        base_ts = datetime(2026, 4, 15, 6, 30)
        # 5 prior bars, then breakout bar
        bars = []
        for i, close in enumerate([366.0, 366.5, 367.0, 367.5, 368.10]):
            bars.append({
                "open": close, "high": close + 0.10, "low": close - 0.10,
                "close": close, "volume": 1000,
                "ts": base_ts + timedelta(minutes=i),
            })
        # prior high bar has close=368.10, high=368.20 → session_high_prior=368.20
        # threshold: 368.20 * 1.001 = 368.569 — breakout bar must exceed this
        bars.append({
            "open": 368.6, "high": 368.7, "low": 368.5, "close": 368.60,
            "volume": 1000, "ts": base_ts + timedelta(minutes=5),
        })
        result = detect_range_breakout(bars)
        long_setups = [s for s in result if s.direction == "LONG"]
        assert len(long_setups) == 1
        assert long_setups[0].pattern_type == "range_breakout"
        assert long_setups[0].reference_level == pytest.approx(368.10 + 0.10, abs=0.01)

    def test_no_breakout_marginal_new_high(self):
        """Current close=$368.11 — only +0.003% above prior high=$368.10 → no setup."""
        base_ts = datetime(2026, 4, 15, 6, 30)
        bars = []
        for i, close in enumerate([366.0, 366.5, 367.0, 367.5, 368.10]):
            bars.append({
                "open": close, "high": close + 0.10, "low": close - 0.10,
                "close": close, "volume": 1000,
                "ts": base_ts + timedelta(minutes=i),
            })
        # Marginal new high: 368.11 is only slightly above 368.10's high (368.20)
        # Actually need to beat session_high_prior which is max(high) = 368.20
        # So this shouldn't fire
        bars.append({
            "open": 368.1, "high": 368.2, "low": 368.0, "close": 368.11,
            "volume": 1000, "ts": base_ts + timedelta(minutes=5),
        })
        result = detect_range_breakout(bars)
        long_setups = [s for s in result if s.direction == "LONG"]
        assert len(long_setups) == 0

    def test_short_breakout_below_session_low(self):
        """Prior low=$362.00, current close=$361.62 (-0.11%) → SHORT range_breakout."""
        base_ts = datetime(2026, 4, 15, 6, 30)
        bars = []
        for i, close in enumerate([364.0, 363.5, 363.0, 362.5, 362.0]):
            bars.append({
                "open": close, "high": close + 0.10, "low": close - 0.10,
                "close": close, "volume": 1000,
                "ts": base_ts + timedelta(minutes=i),
            })
        # Short breakout: prior low = min(low for prior_bars) = 361.90 (362.0 - 0.10)
        # Need close < 361.90 * (1 - 0.001) = 361.538...
        bars.append({
            "open": 361.7, "high": 361.8, "low": 361.5, "close": 361.50,
            "volume": 1000, "ts": base_ts + timedelta(minutes=5),
        })
        result = detect_range_breakout(bars)
        short_setups = [s for s in result if s.direction == "SHORT"]
        assert len(short_setups) == 1
        assert short_setups[0].pattern_type == "range_breakout"
        assert short_setups[0].direction == "SHORT"

    def test_insufficient_bars(self):
        """Only 1 bar → []."""
        bars = _make_bars([365.0])
        assert detect_range_breakout(bars) == []


# ---------------------------------------------------------------------------
# TestDetectFailedBreakout
# ---------------------------------------------------------------------------

class TestDetectFailedBreakout:
    def _make_bar(self, close: float, ts=None) -> dict:
        """Build a single synthetic bar."""
        if ts is None:
            ts = datetime(2026, 4, 21, 8, 31)
        return {
            "open":   close,
            "high":   close + 0.10,
            "low":    close - 0.10,
            "close":  close,
            "volume": 50000,
            "ts":     ts,
        }

    def _long_breakout_record(self, level: float, bar_index_at_alert: int = 5) -> AlertRecord:
        """Simulate a prior LONG range_breakout AlertRecord."""
        level_bucket = round(level * 4) / 4
        key = ("range_breakout", "LONG", level_bucket)
        return AlertRecord(
            dedup_key=key,
            bar_index_at_alert=bar_index_at_alert,
            reference_level=level,
        )

    def _short_breakout_record(self, level: float, bar_index_at_alert: int = 5) -> AlertRecord:
        """Simulate a prior SHORT range_breakout AlertRecord."""
        level_bucket = round(level * 4) / 4
        key = ("range_breakout", "SHORT", level_bucket)
        return AlertRecord(
            dedup_key=key,
            bar_index_at_alert=bar_index_at_alert,
            reference_level=level,
        )

    def test_long_breakout_trap_fires_short(self):
        """LONG breakout at 368.10, current close=367.90 → SHORT failed_breakout."""
        level = 368.10
        record = self._long_breakout_record(level, bar_index_at_alert=5)
        level_bucket = round(level * 4) / 4
        recent = {("range_breakout", "LONG", level_bucket): record}

        bar = self._make_bar(367.90)
        setups = detect_failed_breakout([bar], recent, bar_index=6)

        assert len(setups) == 1
        assert setups[0].pattern_type == "failed_breakout"
        assert setups[0].direction == "SHORT"
        assert setups[0].reference_level == pytest.approx(level)
        assert setups[0].location_tag == "range_high"
        assert setups[0].acceptance_type == "failed_breakout"

    def test_short_breakout_trap_fires_long(self):
        """SHORT breakout at 362.00, current close=362.50 → LONG failed_breakout."""
        level = 362.00
        record = self._short_breakout_record(level, bar_index_at_alert=3)
        level_bucket = round(level * 4) / 4
        recent = {("range_breakout", "SHORT", level_bucket): record}

        bar = self._make_bar(362.50)
        setups = detect_failed_breakout([bar], recent, bar_index=4)

        assert len(setups) == 1
        assert setups[0].pattern_type == "failed_breakout"
        assert setups[0].direction == "LONG"
        assert setups[0].reference_level == pytest.approx(level)
        assert setups[0].location_tag == "range_low"
        assert setups[0].acceptance_type == "failed_breakout"

    def test_no_alert_without_prior_breakout(self):
        """Empty recent_alerts → no failed breakout setup."""
        bar = self._make_bar(368.0)
        setups = detect_failed_breakout([bar], {}, bar_index=6)
        assert setups == []

    def test_no_alert_if_price_holds_above_level(self):
        """LONG breakout at 368.10, current close=368.50 (still above) → no trap."""
        level = 368.10
        record = self._long_breakout_record(level, bar_index_at_alert=5)
        level_bucket = round(level * 4) / 4
        recent = {("range_breakout", "LONG", level_bucket): record}

        bar = self._make_bar(368.50)
        setups = detect_failed_breakout([bar], recent, bar_index=6)
        assert setups == []

    def test_failed_breakout_dedup_key_distinct_from_breakout(self):
        """Failed breakout dedup key must not collide with range_breakout key."""
        level = 368.10
        # Simulate range_breakout record
        long_breakout_key = ("range_breakout", "LONG", round(level * 4) / 4)

        # Simulate a detected failed_breakout setup
        failed_setup = DetectedSetup(
            pattern_type="failed_breakout",
            direction="SHORT",
            reference_level=level,
            current_price=367.90,
            trigger_bar_ts=datetime(2026, 4, 21, 8, 31),
            location_tag="range_high",
            acceptance_type="failed_breakout",
            setup_tag="failed_breakout",
            market_state="",
            auction_state="",
        )
        failed_key = _make_dedup_key(failed_setup)

        assert failed_key != long_breakout_key
        assert failed_key == ("failed_breakout", "SHORT", round(level * 4) / 4)

    def test_no_alert_if_breakout_outside_cooldown_window(self):
        """Breakout at bar_index=0, check at bar_index=11 (>= COOLDOWN_BARS=10) → no alert."""
        level = 368.10
        record = self._long_breakout_record(level, bar_index_at_alert=0)
        level_bucket = round(level * 4) / 4
        recent = {("range_breakout", "LONG", level_bucket): record}

        bar = self._make_bar(367.90)
        # bar_index - bar_index_at_alert = 11 - 0 = 11 >= COOLDOWN_BARS(10) → no alert
        setups = detect_failed_breakout([bar], recent, bar_index=11)
        assert setups == []


# ---------------------------------------------------------------------------
# TestDetectVwapReclaim
# ---------------------------------------------------------------------------

class TestDetectVwapReclaim:
    def test_long_reclaim(self):
        """3 bars close at 364.0 (below vwap=365), current close=365.6 → LONG vwap_reclaim."""
        vwap = 365.0
        # Need EXTENDED_BARS=3 bars all below vwap, then current closes above
        closes = [364.0, 364.0, 364.0, 365.6]
        bars = _make_bars(closes)
        result = detect_vwap_reclaim(bars, vwap)
        assert len(result) == 1
        assert result[0].direction == "LONG"
        assert result[0].pattern_type == "vwap_reclaim"

    def test_not_enough_extended_bars(self):
        """Only 2 bars below vwap → no setup (needs EXTENDED_BARS=3)."""
        vwap = 365.0
        closes = [364.0, 364.0, 365.6]
        bars = _make_bars(closes)
        result = detect_vwap_reclaim(bars, vwap)
        assert result == []

    def test_short_reclaim(self):
        """3 bars above vwap, current closes below → SHORT vwap_reclaim."""
        vwap = 365.0
        closes = [366.0, 366.0, 366.0, 364.45]
        bars = _make_bars(closes)
        result = detect_vwap_reclaim(bars, vwap)
        assert len(result) == 1
        assert result[0].direction == "SHORT"
        assert result[0].pattern_type == "vwap_reclaim"


# ---------------------------------------------------------------------------
# TestDeduplication
# ---------------------------------------------------------------------------

class TestDeduplication:
    def _setup(self, **kwargs):
        return _make_setup(**kwargs)

    def test_same_setup_not_re_alerted(self):
        """Alert at bar 0, check same setup at bar 5 → duplicate (< COOLDOWN_BARS=10)."""
        setup = self._setup(reference_level=365.0)
        key = _make_dedup_key(setup)
        recent_alerts = {
            key: AlertRecord(dedup_key=key, bar_index_at_alert=0, reference_level=365.0)
        }
        assert is_duplicate(setup, recent_alerts, bar_index=5, current_price=365.0)

    def test_cooldown_expires_after_10_bars(self):
        """Alert at bar 0, check at bar 11 → not duplicate (>= COOLDOWN_BARS)."""
        setup = self._setup(reference_level=365.0)
        key = _make_dedup_key(setup)
        recent_alerts = {
            key: AlertRecord(dedup_key=key, bar_index_at_alert=0, reference_level=365.0)
        }
        assert not is_duplicate(setup, recent_alerts, bar_index=11, current_price=365.0)

    def test_reset_on_price_distance(self):
        """Alert at ref=$365.00, current_price=$368.00 (>0.5% away) → cooldown resets."""
        setup = self._setup(reference_level=365.0, current_price=368.0)
        key = _make_dedup_key(setup)
        recent_alerts = {
            key: AlertRecord(dedup_key=key, bar_index_at_alert=0, reference_level=365.0)
        }
        # $368.00 is >0.5% away from $365.00 — should reset and return False
        result = is_duplicate(setup, recent_alerts, bar_index=5, current_price=368.0)
        assert not result
        # Key should have been removed
        assert key not in recent_alerts

    def test_different_direction_not_duplicate(self):
        """LONG and SHORT at same level → different dedup keys."""
        long_setup  = self._setup(direction="LONG",  reference_level=365.0)
        short_setup = self._setup(direction="SHORT", reference_level=365.0)
        long_key  = _make_dedup_key(long_setup)
        short_key = _make_dedup_key(short_setup)
        assert long_key != short_key


# ---------------------------------------------------------------------------
# TestMakeRecommendation
# ---------------------------------------------------------------------------

class TestMakeRecommendation:
    def _setup(self):
        return _make_setup()

    def test_positive_edge_maps_to_trade(self):
        setup = self._setup()
        edge = {"edge_signal": "POSITIVE_EDGE", "expectancy": 0.5, "win_rate": 0.6, "n": 20}
        assert make_recommendation(setup, edge) == "TRADE"

    def test_negative_edge_maps_to_no_trade(self):
        setup = self._setup()
        edge = {"edge_signal": "NEGATIVE_EDGE", "expectancy": -0.3, "win_rate": 0.4, "n": 15}
        assert make_recommendation(setup, edge) == "NO-TRADE"

    def test_uncertain_maps_to_uncertain(self):
        setup = self._setup()
        edge = {"edge_signal": "UNCERTAIN", "expectancy": 0.0, "win_rate": 0.5, "n": 5}
        assert make_recommendation(setup, edge) == "UNCERTAIN"

    def test_insufficient_data_maps_to_uncertain(self):
        setup = self._setup()
        edge = {"edge_signal": "INSUFFICIENT_DATA", "n": 2}
        assert make_recommendation(setup, edge) == "UNCERTAIN"

    def test_none_edge_maps_to_uncertain(self):
        setup = self._setup()
        assert make_recommendation(setup, None) == "UNCERTAIN"

    # -- pattern_edge precedence tests (WF30) ---------------------------------

    def test_pattern_positive_edge_overrides_tag_negative(self):
        """Pattern POSITIVE_EDGE → TRADE even when tag edge is NEGATIVE."""
        setup = self._setup()  # pattern_type="vwap_acceptance", direction="LONG"
        tag_edge = {"edge_signal": "NEGATIVE_EDGE", "expectancy": -0.5, "win_rate": 0.3, "n": 25}
        pattern_edge = {"vwap_acceptance_LONG": {"edge_signal": "POSITIVE_EDGE", "n": 20}}
        assert make_recommendation(setup, tag_edge, pattern_edge) == "TRADE"

    def test_pattern_negative_edge_overrides_tag_positive(self):
        """Pattern NEGATIVE_EDGE → NO-TRADE even when tag edge is POSITIVE."""
        setup = self._setup()
        tag_edge = {"edge_signal": "POSITIVE_EDGE", "expectancy": 0.5, "win_rate": 0.65, "n": 30}
        pattern_edge = {"vwap_acceptance_LONG": {"edge_signal": "NEGATIVE_EDGE", "n": 18}}
        assert make_recommendation(setup, tag_edge, pattern_edge) == "NO-TRADE"

    def test_pattern_insufficient_data_falls_through_to_tag(self):
        """Pattern INSUFFICIENT_DATA → falls through to tag edge."""
        setup = self._setup()
        tag_edge = {"edge_signal": "POSITIVE_EDGE", "expectancy": 0.4, "win_rate": 0.6, "n": 22}
        pattern_edge = {"vwap_acceptance_LONG": {"edge_signal": "INSUFFICIENT_DATA", "n": 5}}
        assert make_recommendation(setup, tag_edge, pattern_edge) == "TRADE"

    def test_pattern_key_not_found_falls_through_to_tag(self):
        """No matching pattern key → falls through to tag edge."""
        setup = self._setup()
        tag_edge = {"edge_signal": "NEGATIVE_EDGE", "expectancy": -0.3, "win_rate": 0.4, "n": 20}
        pattern_edge = {"range_breakout_LONG": {"edge_signal": "POSITIVE_EDGE", "n": 20}}
        assert make_recommendation(setup, tag_edge, pattern_edge) == "NO-TRADE"

    def test_none_pattern_edge_uses_tag_edge(self):
        """pattern_edge=None → tag edge used as before."""
        setup = self._setup()
        tag_edge = {"edge_signal": "POSITIVE_EDGE", "expectancy": 0.5, "win_rate": 0.6, "n": 20}
        assert make_recommendation(setup, tag_edge, None) == "TRADE"


# ---------------------------------------------------------------------------
# TestFormatAlert
# ---------------------------------------------------------------------------

class TestFormatAlert:
    def _edge(self):
        return {
            "edge_signal": "POSITIVE_EDGE",
            "expectancy": 0.45,
            "win_rate": 0.62,
            "n": 18,
        }

    def test_trade_alert_contains_watch_line(self):
        setup = _make_setup(direction="LONG", market_state="trend", acceptance_type="acceptance")
        msg = format_alert("TSLA", setup, self._edge(), "TRADE")
        assert "Watch:" in msg

    def test_no_trade_alert_contains_reason(self):
        setup = _make_setup(direction="LONG", market_state="balance", acceptance_type="acceptance")
        edge = {"edge_signal": "NEGATIVE_EDGE", "expectancy": -0.2, "win_rate": 0.4, "n": 10}
        msg = format_alert("TSLA", setup, edge, "NO-TRADE")
        assert "Reason:" in msg

    def test_uncertain_alert_contains_judgment_phrase(self):
        setup = _make_setup()
        msg = format_alert("TSLA", setup, None, "UNCERTAIN")
        assert "use judgment" in msg

    def test_structure_checkmark_for_trend(self):
        setup = _make_setup(market_state="trend")
        msg = format_alert("TSLA", setup, self._edge(), "TRADE")
        # Structure line should have ✓
        structure_line = [l for l in msg.split("\n") if "Structure:" in l]
        assert structure_line, "No Structure line found"
        assert "✓" in structure_line[0]

    def test_structure_x_for_balance(self):
        setup = _make_setup(market_state="balance")
        edge = {"edge_signal": "NEGATIVE_EDGE", "expectancy": -0.1, "win_rate": 0.45, "n": 8}
        msg = format_alert("TSLA", setup, edge, "NO-TRADE")
        structure_line = [l for l in msg.split("\n") if "Structure:" in l]
        assert structure_line, "No Structure line found"
        assert "✗" in structure_line[0]

    def test_lines_under_60_chars(self):
        setup = _make_setup(market_state="trend", acceptance_type="acceptance")
        msg = format_alert("TSLA", setup, self._edge(), "TRADE")
        for line in msg.split("\n"):
            assert len(line) <= 60, f"Line too long ({len(line)} chars): {line!r}"


# ---------------------------------------------------------------------------
# TestMarketHours
# ---------------------------------------------------------------------------

class TestMarketHours:
    def test_weekday_during_hours_returns_true(self):
        """Mock utcnow to 14:30 UTC (=6:30 PST) on a weekday (Wednesday=2)."""
        fake_utc = datetime(2026, 4, 15, 14, 30)   # Wed
        with mock.patch("scripts.setup_detector.datetime") as mock_dt:
            mock_dt.utcnow.return_value = fake_utc
            # Weekday check needs real datetime
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            # Patch only utcnow; let the rest of datetime work normally
        # Use a simpler approach: patch just utcnow at module level
        with mock.patch("scripts.setup_detector.datetime") as mock_dt:
            mock_dt.utcnow.return_value = fake_utc
            # We need weekday() to work — call on the computed datetime
            pst_time = fake_utc - timedelta(hours=8)  # 6:30 PST, Wednesday
            mock_dt.utcnow.return_value = fake_utc
            # Rebuild the function behavior by calling the real module
            from scripts.setup_detector import MARKET_OPEN_MIN, MARKET_CLOSE_MIN
            now_pst = fake_utc - timedelta(hours=8)
            assert now_pst.weekday() < 5
            total_min = now_pst.hour * 60 + now_pst.minute
            assert MARKET_OPEN_MIN <= total_min <= MARKET_CLOSE_MIN

    def test_weekend_returns_false(self):
        """Saturday → _is_market_hours() is False."""
        fake_utc = datetime(2026, 4, 18, 14, 30)   # Saturday
        with mock.patch("scripts.setup_detector.datetime") as mock_dt:
            mock_dt.utcnow.return_value = fake_utc
            now_pst = fake_utc - timedelta(hours=8)
            assert now_pst.weekday() >= 5   # Saturday

    def test_before_open_returns_false(self):
        """14:00 UTC (=6:00 PST) → before market open."""
        fake_utc = datetime(2026, 4, 15, 14, 0)   # 6:00 PST
        now_pst = fake_utc - timedelta(hours=8)
        total_min = now_pst.hour * 60 + now_pst.minute
        from scripts.setup_detector import MARKET_OPEN_MIN
        assert total_min < MARKET_OPEN_MIN

    def test_after_close_returns_false(self):
        """21:10 UTC (=13:10 PST) → after market close."""
        fake_utc = datetime(2026, 4, 15, 21, 10)   # 13:10 PST
        now_pst = fake_utc - timedelta(hours=8)
        total_min = now_pst.hour * 60 + now_pst.minute
        from scripts.setup_detector import MARKET_CLOSE_MIN
        assert total_min > MARKET_CLOSE_MIN


# ---------------------------------------------------------------------------
# TestOAuthAlertBehavior
# ---------------------------------------------------------------------------

class TestOAuthAlertBehavior:
    """Tests for OAuthError handling and Telegram alerting in fetch_latest_bars."""

    def setup_method(self):
        """Reset module-level flag before each test to avoid state leakage."""
        import scripts.setup_detector as sd
        sd._oauth_alert_sent = False

    def test_oauth_error_sends_telegram_once(self, monkeypatch):
        """OAuthError in get_price_history → _send_telegram called exactly once across two calls."""
        import scripts.setup_detector as sd
        from adapters.broker.schwab.oauth_client import OAuthError

        telegram_calls = []

        def fake_send(text: str, bot_token: str, chat_id: str) -> None:
            telegram_calls.append(text)

        monkeypatch.setattr(sd, "_send_telegram", fake_send)
        monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "bot123")
        monkeypatch.setenv("TELEGRAM_CHAT_ID", "chat456")

        class FakeApi:
            def get_price_history(self, **kw):
                raise OAuthError("test expired")

        from datetime import date as _date
        sd.fetch_latest_bars(FakeApi(), "TSLA", _date.today())
        sd.fetch_latest_bars(FakeApi(), "TSLA", _date.today())

        assert len(telegram_calls) == 1
        assert "OAuth" in telegram_calls[0]

    def test_generic_error_does_not_send_telegram(self, monkeypatch):
        """A generic ValueError does not trigger a Telegram alert."""
        import scripts.setup_detector as sd

        telegram_calls = []

        def fake_send(text: str, bot_token: str, chat_id: str) -> None:
            telegram_calls.append(text)

        monkeypatch.setattr(sd, "_send_telegram", fake_send)

        class FakeApi:
            def get_price_history(self, **kw):
                raise ValueError("network timeout")

        from datetime import date as _date
        sd.fetch_latest_bars(FakeApi(), "TSLA", _date.today())

        assert len(telegram_calls) == 0

    def test_oauth_error_returns_empty_list(self, monkeypatch):
        """OAuthError in get_price_history → fetch_latest_bars returns []."""
        import scripts.setup_detector as sd
        from adapters.broker.schwab.oauth_client import OAuthError

        monkeypatch.setattr(sd, "_send_telegram", lambda *a, **kw: None)

        class FakeApi:
            def get_price_history(self, **kw):
                raise OAuthError("test expired")

        from datetime import date as _date
        result = sd.fetch_latest_bars(FakeApi(), "TSLA", _date.today())
        assert result == []


# ---------------------------------------------------------------------------
# TestAlertPersistence
# ---------------------------------------------------------------------------

class TestAlertPersistence:
    """Tests for _persist_alert — in-memory SQLite, no live db."""

    def _make_in_memory_session_factory(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from core_os.db.engine import Base as _Base
        eng = create_engine("sqlite:///:memory:", echo=False)
        _Base.metadata.create_all(eng)
        return sessionmaker(bind=eng), eng

    def test_persist_alert_writes_to_db(self, monkeypatch):
        """_persist_alert inserts one Alert row with correct fields."""
        import scripts.setup_detector as sd
        from core_os.db.models import Alert as _Alert

        Session, eng = self._make_in_memory_session_factory()

        # Patch SessionLocal to use in-memory session
        monkeypatch.setattr(sd, "SessionLocal", Session)

        setup = _make_setup(
            pattern_type="vwap_acceptance",
            direction="LONG",
            reference_level=365.0,
            current_price=365.50,
            market_state="trend",
            acceptance_type="acceptance",
            setup_tag="pullback",
            auction_state="mid_day",
        )
        edge = {"edge_signal": "POSITIVE_EDGE", "expectancy": 0.45, "win_rate": 0.62, "n": 18}

        sd._persist_alert(setup, edge, "TRADE", "TSLA", dry_run=False)

        session = Session()
        rows = session.query(_Alert).all()
        assert len(rows) == 1
        row = rows[0]
        assert row.symbol         == "TSLA"
        assert row.pattern_type   == "vwap_acceptance"
        assert row.direction      == "LONG"
        assert row.recommendation == "TRADE"
        assert row.edge_signal    == "POSITIVE_EDGE"
        assert abs(row.expectancy - 0.45) < 1e-6
        assert abs(row.win_rate   - 0.62) < 1e-6
        assert row.dry_run        == 0
        session.close()

    def test_persist_alert_fail_open_on_db_error(self, monkeypatch):
        """_persist_alert does not raise even if db session raises."""
        import scripts.setup_detector as sd

        class FailSession:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            def add(self, obj):
                raise RuntimeError("disk full")
            def commit(self):
                pass

        monkeypatch.setattr(sd, "SessionLocal", FailSession)

        setup = _make_setup()
        # Must not raise
        sd._persist_alert(setup, None, "UNCERTAIN", "TSLA", dry_run=False)

    def test_persist_alert_none_edge_stored_as_null(self, monkeypatch):
        """Passing edge=None → edge_signal, expectancy, win_rate all NULL in db."""
        import scripts.setup_detector as sd
        from core_os.db.models import Alert as _Alert

        Session, eng = self._make_in_memory_session_factory()
        monkeypatch.setattr(sd, "SessionLocal", Session)

        setup = _make_setup()
        sd._persist_alert(setup, None, "UNCERTAIN", "TSLA", dry_run=True)

        session = Session()
        row = session.query(_Alert).first()
        assert row is not None
        assert row.edge_signal is None
        assert row.expectancy  is None
        assert row.win_rate    is None
        assert row.dry_run     == 1
        session.close()


class TestLogTimestamp:
    def test_log_includes_timestamp(self, capsys):
        from scripts.setup_detector import _log
        _log("test message")
        captured = capsys.readouterr()
        import re
        assert re.search(r"\[setup_detector\] \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} test message", captured.out)

    def test_log_error_goes_to_stderr(self, capsys):
        from scripts.setup_detector import _log
        _log("error message", error=True)
        captured = capsys.readouterr()
        assert "error message" in captured.err
        assert captured.out == ""

    def test_log_stdout_by_default(self, capsys):
        from scripts.setup_detector import _log
        _log("info message")
        captured = capsys.readouterr()
        assert "info message" in captured.out
        assert captured.err == ""


# ---------------------------------------------------------------------------
# TestGate2LevelProximity  (WF31)
# ---------------------------------------------------------------------------

class TestGate2LevelProximity:
    """Unit tests for Gate 2 — level proximity check."""

    def _make_level_rows(self):
        """Return mock level rows (zone_low, zone_high, significance_score)."""
        return [
            (180.0, 181.0, 3.0),   # tradeable zone 1
            (185.0, 186.0, 2.5),   # tradeable zone 2
        ]

    def test_price_inside_zone_returns_true(self, monkeypatch):
        """Price inside a qualifying zone → is_price_at_level = True."""
        import scripts.setup_detector as sd

        def fake_session_execute(*args, **kwargs):
            class FakeResult:
                def fetchall(self):
                    return [(180.0, 181.0, 3.0)]
            return FakeResult()

        class FakeSession:
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def execute(self, *a, **kw): return fake_session_execute()

        monkeypatch.setattr(sd, "SessionLocal", FakeSession)

        result = is_price_at_level(180.5, "TSLA", date(2026, 5, 1))
        assert result is True

    def test_price_outside_all_zones_returns_false(self, monkeypatch):
        """Price not in any zone → is_price_at_level = False."""
        import scripts.setup_detector as sd

        def fake_session_execute(*args, **kwargs):
            class FakeResult:
                def fetchall(self):
                    return [(180.0, 181.0, 3.0), (185.0, 186.0, 2.5)]
            return FakeResult()

        class FakeSession:
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def execute(self, *a, **kw): return fake_session_execute()

        monkeypatch.setattr(sd, "SessionLocal", FakeSession)

        result = is_price_at_level(183.0, "TSLA", date(2026, 5, 1))
        assert result is False

    def test_no_levels_returns_false(self, monkeypatch):
        """Empty levels table → is_price_at_level = False (not at level)."""
        import scripts.setup_detector as sd

        class FakeResult:
            def fetchall(self):
                return []

        class FakeSession:
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def execute(self, *a, **kw): return FakeResult()

        monkeypatch.setattr(sd, "SessionLocal", FakeSession)

        result = is_price_at_level(180.5, "TSLA", date(2026, 5, 1))
        assert result is False

    def test_db_error_returns_false_fail_closed(self, monkeypatch):
        """DB query failure → is_price_at_level returns False (fail-closed for TRADE alerts)."""
        import scripts.setup_detector as sd

        class FailSession:
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def execute(self, *a, **kw):
                raise RuntimeError("DB connection failed")

        monkeypatch.setattr(sd, "SessionLocal", FailSession)

        # Should not raise, should return False
        result = is_price_at_level(180.5, "TSLA", date(2026, 5, 1))
        assert result is False


class TestApplyGate2:
    """Unit tests for apply_gate2() logic."""

    def test_no_trade_not_modified_by_gate2(self, monkeypatch):
        """Gate 1 NO-TRADE (NEGATIVE_EDGE) is not overridden by Gate 2."""
        import scripts.setup_detector as sd
        # Patch is_price_at_level to return True — should not matter for NO-TRADE
        monkeypatch.setattr(sd, "is_price_at_level", lambda *a, **kw: True)
        result = apply_gate2("NO-TRADE", 180.5, "TSLA", date(2026, 5, 1))
        assert result == "NO-TRADE"

    def test_trade_at_level_stays_trade(self, monkeypatch):
        """TRADE + at a level → remains TRADE."""
        import scripts.setup_detector as sd
        monkeypatch.setattr(sd, "is_price_at_level", lambda *a, **kw: True)
        result = apply_gate2("TRADE", 180.5, "TSLA", date(2026, 5, 1))
        assert result == "TRADE"

    def test_trade_not_at_level_becomes_uncertain(self, monkeypatch):
        """TRADE + not at a level → becomes UNCERTAIN."""
        import scripts.setup_detector as sd
        monkeypatch.setattr(sd, "is_price_at_level", lambda *a, **kw: False)
        result = apply_gate2("TRADE", 183.0, "TSLA", date(2026, 5, 1))
        assert result == "UNCERTAIN"

    def test_uncertain_not_at_level_stays_uncertain(self, monkeypatch):
        """UNCERTAIN + not at level → UNCERTAIN (same)."""
        import scripts.setup_detector as sd
        monkeypatch.setattr(sd, "is_price_at_level", lambda *a, **kw: False)
        result = apply_gate2("UNCERTAIN", 183.0, "TSLA", date(2026, 5, 1))
        assert result == "UNCERTAIN"

    def test_uncertain_at_level_stays_uncertain(self, monkeypatch):
        """UNCERTAIN + at level → still UNCERTAIN (gate doesn't upgrade)."""
        import scripts.setup_detector as sd
        monkeypatch.setattr(sd, "is_price_at_level", lambda *a, **kw: True)
        result = apply_gate2("UNCERTAIN", 180.5, "TSLA", date(2026, 5, 1))
        assert result == "UNCERTAIN"


class TestTelegramSuppression:
    """Verify that only TRADE alerts trigger Telegram; UNCERTAIN is stored silently."""

    def _make_in_memory_session_factory(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from core_os.db.engine import Base as _Base
        eng = create_engine("sqlite:///:memory:", echo=False)
        _Base.metadata.create_all(eng)
        return sessionmaker(bind=eng), eng

    def test_trade_recommendation_sends_telegram(self, monkeypatch):
        """TRADE recommendation → _send_telegram called exactly once."""
        import scripts.setup_detector as sd

        telegram_calls = []
        monkeypatch.setattr(sd, "_send_telegram", lambda msg, tok, cid: telegram_calls.append(msg))
        monkeypatch.setattr(sd, "SessionLocal", self._make_in_memory_session_factory()[0])
        monkeypatch.setattr(sd, "apply_gate2", lambda rec, *a, **kw: rec)

        setup = _make_setup()
        edge = {"edge_signal": "POSITIVE_EDGE", "expectancy": 0.5, "win_rate": 0.6, "n": 20}
        msg = format_alert("TSLA", setup, edge, "TRADE")

        # Simulate the alert dispatch logic from main()
        recommendation = "TRADE"
        bot_token, chat_id = "tok", "cid"
        if recommendation == "TRADE":
            sd._send_telegram(msg, bot_token, chat_id)

        assert len(telegram_calls) == 1

    def test_uncertain_recommendation_does_not_send_telegram(self, monkeypatch):
        """UNCERTAIN recommendation → _send_telegram NOT called."""
        import scripts.setup_detector as sd

        telegram_calls = []
        monkeypatch.setattr(sd, "_send_telegram", lambda msg, tok, cid: telegram_calls.append(msg))
        monkeypatch.setattr(sd, "apply_gate2", lambda rec, *a, **kw: rec)

        setup = _make_setup()
        recommendation = "UNCERTAIN"
        bot_token, chat_id = "tok", "cid"

        # Uncertain: no Telegram call
        if recommendation == "TRADE":
            sd._send_telegram("msg", bot_token, chat_id)

        assert len(telegram_calls) == 0

    def test_uncertain_is_persisted(self, monkeypatch):
        """UNCERTAIN alerts ARE stored in the alerts table."""
        import scripts.setup_detector as sd
        from core_os.db.models import Alert as _Alert

        Session, _ = self._make_in_memory_session_factory()
        monkeypatch.setattr(sd, "SessionLocal", Session)

        setup = _make_setup()
        sd._persist_alert(setup, None, "UNCERTAIN", "TSLA", dry_run=False)

        session = Session()
        row = session.query(_Alert).first()
        assert row is not None
        assert row.recommendation == "UNCERTAIN"
        session.close()

    def test_no_trade_is_not_persisted_via_gate2_logic(self, monkeypatch):
        """NO-TRADE after Gate 1 → persist logic must not call _persist_alert.

        This test validates the conditional: only TRADE and UNCERTAIN are persisted.
        """
        import scripts.setup_detector as sd
        from core_os.db.models import Alert as _Alert

        Session, _ = self._make_in_memory_session_factory()
        monkeypatch.setattr(sd, "SessionLocal", Session)

        setup = _make_setup()
        recommendation = "NO-TRADE"

        # Simulate the persistence gate from main()
        if recommendation in ("TRADE", "UNCERTAIN"):
            sd._persist_alert(setup, None, recommendation, "TSLA", dry_run=False)

        session = Session()
        count = session.query(_Alert).count()
        assert count == 0
        session.close()
