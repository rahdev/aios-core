"""Unit tests for scripts/plan_monitor.py — no live DB or API calls."""

import json
import sys
from datetime import date
from pathlib import Path
from unittest import mock

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from scripts.plan_monitor import (
    PROXIMITY_PCT,
    build_alert_key,
    format_zone_alert,
    is_in_zone,
    load_today_plan,
    parse_setups,
    should_alert,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_setup(
    rank="PRIMARY",
    direction="LONG",
    zone_low=420.0,
    zone_high=422.0,
    stop=418.0,
    target_1=430.0,
    target_2=438.0,
    entry_type="Fade",
) -> dict:
    return {
        "rank": rank,
        "direction": direction,
        "zone_low": zone_low,
        "zone_high": zone_high,
        "stop": stop,
        "target_1": target_1,
        "target_2": target_2,
        "entry_type": entry_type,
    }


def _make_trade_plan_row(setups: list, mode: str = "eod"):
    """Build a mock TradePlan ORM row."""
    row = mock.MagicMock()
    row.setups_json = json.dumps(setups)
    row.mode = mode
    return row


# ---------------------------------------------------------------------------
# TestIsInZone
# ---------------------------------------------------------------------------


class TestIsInZone:
    """Verify zone boundary logic with buffer."""

    def test_long_within_buffer_returns_true(self):
        # Price just below zone_low but within 0.3% buffer
        zone_low, zone_high = 420.0, 422.0
        buffer = zone_high * PROXIMITY_PCT  # ~1.27
        price = zone_low - buffer + 0.01   # just inside lower boundary
        assert is_in_zone(price, zone_low, zone_high) is True

    def test_long_above_zone_plus_buffer_returns_false(self):
        zone_low, zone_high = 420.0, 422.0
        buffer = zone_high * PROXIMITY_PCT
        price = zone_high + buffer + 1.0   # clearly above
        assert is_in_zone(price, zone_low, zone_high) is False

    def test_short_within_buffer_returns_true(self):
        # SHORT setup — price within zone_low–zone_high (works same as LONG)
        zone_low, zone_high = 418.0, 420.0
        price = 419.0   # middle of zone
        assert is_in_zone(price, zone_low, zone_high) is True

    def test_short_below_zone_minus_buffer_returns_false(self):
        zone_low, zone_high = 418.0, 420.0
        buffer = zone_high * PROXIMITY_PCT
        price = zone_low - buffer - 1.0   # clearly below
        assert is_in_zone(price, zone_low, zone_high) is False

    def test_price_exactly_at_zone_low_returns_true(self):
        zone_low, zone_high = 420.0, 422.0
        assert is_in_zone(zone_low, zone_low, zone_high) is True

    def test_price_exactly_at_zone_high_returns_true(self):
        zone_low, zone_high = 420.0, 422.0
        assert is_in_zone(zone_high, zone_low, zone_high) is True

    def test_zero_proximity_pct_only_true_when_exactly_in_zone(self):
        zone_low, zone_high = 420.0, 422.0
        # Exactly inside → True
        assert is_in_zone(421.0, zone_low, zone_high, proximity_pct=0.0) is True
        # Exactly outside → False
        assert is_in_zone(419.99, zone_low, zone_high, proximity_pct=0.0) is False
        assert is_in_zone(422.01, zone_low, zone_high, proximity_pct=0.0) is False


# ---------------------------------------------------------------------------
# TestBuildAlertKey
# ---------------------------------------------------------------------------


class TestBuildAlertKey:
    def test_consistent_key_for_same_rank_and_zone(self):
        key1 = build_alert_key("PRIMARY", 420.0)
        key2 = build_alert_key("PRIMARY", 420.0)
        assert key1 == key2

    def test_different_zone_low_gives_different_key(self):
        key1 = build_alert_key("PRIMARY", 420.0)
        key2 = build_alert_key("PRIMARY", 421.0)
        assert key1 != key2

    def test_different_rank_gives_different_key(self):
        key1 = build_alert_key("PRIMARY", 420.0)
        key2 = build_alert_key("SECONDARY", 420.0)
        assert key1 != key2

    def test_key_includes_rank_and_zone(self):
        key = build_alert_key("TERTIARY", 415.50)
        assert "TERTIARY" in key
        assert "415.50" in key


# ---------------------------------------------------------------------------
# TestShouldAlert (deduplication)
# ---------------------------------------------------------------------------


class TestShouldAlert:
    def test_first_call_returns_true(self):
        alerted: set = set()
        key = build_alert_key("PRIMARY", 420.0)
        assert should_alert(key, alerted) is True

    def test_second_call_same_setup_returns_false(self):
        alerted: set = set()
        key = build_alert_key("PRIMARY", 420.0)
        alerted.add(key)
        assert should_alert(key, alerted) is False

    def test_different_setup_returns_true(self):
        alerted: set = set()
        key1 = build_alert_key("PRIMARY", 420.0)
        key2 = build_alert_key("SECONDARY", 410.0)
        alerted.add(key1)
        assert should_alert(key2, alerted) is True


# ---------------------------------------------------------------------------
# TestLoadTodayPlan
# ---------------------------------------------------------------------------


class TestLoadTodayPlan:
    def test_returns_eod_when_both_modes_exist(self):
        """EOD plan is preferred over premarket."""
        eod_row     = _make_trade_plan_row([_make_setup()], mode="eod")
        premarket_row = _make_trade_plan_row([_make_setup(zone_low=410.0)], mode="premarket")

        def mock_first():
            # first() called twice: once for "eod" (returns eod_row), once for "premarket"
            call_count = getattr(mock_first, "_calls", 0)
            mock_first._calls = call_count + 1
            if call_count == 0:
                return eod_row
            return premarket_row

        mock_query = mock.MagicMock()
        mock_query.filter.return_value.first.side_effect = [eod_row, premarket_row]

        with mock.patch("scripts.plan_monitor.SessionLocal") as mock_session_cls:
            ctx = mock.MagicMock()
            ctx.__enter__ = mock.Mock(return_value=ctx)
            ctx.__exit__ = mock.Mock(return_value=False)
            ctx.query.return_value = mock_query
            mock_session_cls.return_value = ctx

            result = load_today_plan("TSLA", date(2026, 5, 19))

        assert result is eod_row

    def test_returns_premarket_when_only_premarket_exists(self):
        """Falls back to premarket when eod is not available."""
        premarket_row = _make_trade_plan_row([_make_setup()], mode="premarket")

        mock_query = mock.MagicMock()
        mock_query.filter.return_value.first.side_effect = [None, premarket_row]

        with mock.patch("scripts.plan_monitor.SessionLocal") as mock_session_cls:
            ctx = mock.MagicMock()
            ctx.__enter__ = mock.Mock(return_value=ctx)
            ctx.__exit__ = mock.Mock(return_value=False)
            ctx.query.return_value = mock_query
            mock_session_cls.return_value = ctx

            result = load_today_plan("TSLA", date(2026, 5, 19))

        assert result is premarket_row

    def test_returns_none_when_no_plan_exists(self):
        """Returns None when no plan for today."""
        mock_query = mock.MagicMock()
        mock_query.filter.return_value.first.side_effect = [None, None]

        with mock.patch("scripts.plan_monitor.SessionLocal") as mock_session_cls:
            ctx = mock.MagicMock()
            ctx.__enter__ = mock.Mock(return_value=ctx)
            ctx.__exit__ = mock.Mock(return_value=False)
            ctx.query.return_value = mock_query
            mock_session_cls.return_value = ctx

            result = load_today_plan("TSLA", date(2026, 5, 19))

        assert result is None


# ---------------------------------------------------------------------------
# TestParseSetups
# ---------------------------------------------------------------------------


class TestParseSetups:
    def test_valid_setups_parsed(self):
        setups = [
            _make_setup("PRIMARY",   "LONG",  420.0, 422.0),
            _make_setup("SECONDARY", "SHORT", 430.0, 432.0),
        ]
        result = parse_setups(json.dumps(setups))
        assert len(result) == 2
        assert result[0]["rank"] == "PRIMARY"

    def test_invalid_direction_filtered_out(self):
        setups = [
            _make_setup("PRIMARY", "NEUTRAL", 420.0, 422.0),
        ]
        result = parse_setups(json.dumps(setups))
        assert len(result) == 0

    def test_null_zone_filtered_out(self):
        setup = _make_setup("PRIMARY", "LONG")
        setup["zone_low"] = None
        result = parse_setups(json.dumps([setup]))
        assert len(result) == 0

    def test_bad_json_returns_empty(self):
        result = parse_setups("not valid json{{{")
        assert result == []

    def test_empty_list_returns_empty(self):
        result = parse_setups("[]")
        assert result == []


# ---------------------------------------------------------------------------
# TestFormatZoneAlert
# ---------------------------------------------------------------------------


class TestFormatZoneAlert:
    def test_primary_long_alert_format(self):
        setup = _make_setup("PRIMARY", "LONG", 420.0, 422.0, stop=418.0,
                            target_1=430.0, target_2=438.0, entry_type="Fade")
        msg = format_zone_alert(setup, current_price=421.50)
        assert "🎯" in msg
        assert "PRIMARY" in msg
        assert "LONG" in msg
        assert "$420.00–$422.00" in msg
        assert "$421.50" in msg
        assert "$418.00" in msg
        assert "$430.00" in msg
        assert "$438.00" in msg

    def test_secondary_uses_correct_emoji(self):
        setup = _make_setup("SECONDARY", "SHORT", 430.0, 432.0)
        msg = format_zone_alert(setup, 431.0)
        assert "🔶" in msg

    def test_tertiary_uses_correct_emoji(self):
        setup = _make_setup("TERTIARY", "SHORT", 410.0, 412.0)
        msg = format_zone_alert(setup, 411.0)
        assert "🔹" in msg

    def test_missing_targets_shown_as_na(self):
        setup = _make_setup()
        setup["target_1"] = None
        setup["target_2"] = None
        msg = format_zone_alert(setup, 421.0)
        assert "n/a" in msg
