"""Unit tests for scripts/replay_alerts.py."""
import sys
from datetime import datetime, timedelta
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core_os.db.engine import Base
from core_os.db.models import Alert, Bar
from scripts.replay_alerts import (
    _find_trigger_bar_index,
    _load_alert_dates,
    _load_alerts,
    format_replay_report,
    persist_outcomes,
    simulate_replay,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_alert_dict(**overrides) -> dict:
    defaults = {
        "id":              1,
        "symbol":          "TSLA",
        "fired_at":        datetime(2026, 4, 22, 6, 39),
        "pattern_type":    "vwap_acceptance",
        "direction":       "LONG",
        "reference_level": 365.0,
        "current_price":   365.50,
        "location_tag":    "vwap",
        "acceptance_type": "acceptance",
        "setup_tag":       "pullback",
        "market_state":    "trend",
        "auction_state":   "mid_day",
        "edge_signal":     "POSITIVE_EDGE",
        "expectancy":      0.45,
        "win_rate":        0.62,
        "recommendation":  "TRADE",
        "dry_run":         0,
    }
    defaults.update(overrides)
    return defaults


def _make_bars(n: int, base_close: float = 365.0,
               base_ts: datetime | None = None) -> list[dict]:
    """Build n synthetic bar dicts at 1-minute intervals."""
    if base_ts is None:
        base_ts = datetime(2026, 4, 22, 6, 30)
    bars = []
    for i in range(n):
        close = base_close + i * 0.10
        bars.append({
            "ts":     base_ts + timedelta(minutes=i),
            "open":   close,
            "high":   close + 0.05,
            "low":    close - 0.05,
            "close":  close,
            "volume": 1000,
        })
    return bars


def _in_memory_session_factory():
    eng = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(eng)
    return sessionmaker(bind=eng), eng


# ---------------------------------------------------------------------------
# TestLoadAlerts
# ---------------------------------------------------------------------------

class TestLoadAlerts:
    def test_returns_empty_when_no_rows(self, monkeypatch):
        """_load_alerts returns [] when table has no rows for the date."""
        Session, _ = _in_memory_session_factory()
        import scripts.replay_alerts as ra
        monkeypatch.setattr(ra, "SessionLocal", Session)

        result = _load_alerts("2026-04-22", "TSLA")
        assert result == []

    def test_filters_by_date_and_symbol(self, monkeypatch):
        """Returns only alerts matching both date and symbol."""
        Session, _ = _in_memory_session_factory()
        import scripts.replay_alerts as ra
        monkeypatch.setattr(ra, "SessionLocal", Session)

        session = Session()
        # Two matching rows
        for direction in ("LONG", "SHORT"):
            session.add(Alert(
                symbol="TSLA", fired_at=datetime(2026, 4, 22, 6, 39),
                pattern_type="vwap_acceptance", direction=direction,
                reference_level=365.0, current_price=365.5,
                location_tag="vwap", acceptance_type="acceptance",
                setup_tag="pullback", market_state="trend",
                auction_state="mid_day", recommendation="TRADE", dry_run=0,
            ))
        # One non-matching row (different date)
        session.add(Alert(
            symbol="TSLA", fired_at=datetime(2026, 4, 21, 6, 39),
            pattern_type="vwap_acceptance", direction="LONG",
            reference_level=365.0, current_price=365.5,
            location_tag="vwap", acceptance_type="acceptance",
            setup_tag="pullback", market_state="trend",
            auction_state="mid_day", recommendation="TRADE", dry_run=0,
        ))
        session.commit()
        session.close()

        result = _load_alerts("2026-04-22", "TSLA")
        assert len(result) == 2
        assert all(r["symbol"] == "TSLA" for r in result)
        assert all(r["fired_at"].date().isoformat() == "2026-04-22" for r in result)


# ---------------------------------------------------------------------------
# TestFindTriggerBarIndex
# ---------------------------------------------------------------------------

class TestFindTriggerBarIndex:
    def test_exact_match(self):
        bars = _make_bars(5)
        fired_at = bars[2]["ts"]
        idx = _find_trigger_bar_index(bars, fired_at)
        assert idx == 2

    def test_nearest_within_90s(self):
        bars = _make_bars(5)
        # fired_at is 45s after bars[2]["ts"] → bars[3] is 15s after fired_at (closer)
        fired_at = bars[2]["ts"] + timedelta(seconds=45)
        idx = _find_trigger_bar_index(bars, fired_at)
        assert idx == 3

    def test_no_match_beyond_90s(self):
        bars = _make_bars(5)
        # fired_at is 120s before the first bar → all beyond 90s
        fired_at = bars[0]["ts"] - timedelta(seconds=120)
        idx = _find_trigger_bar_index(bars, fired_at)
        assert idx is None


# ---------------------------------------------------------------------------
# TestSimulateReplay
# ---------------------------------------------------------------------------

class TestSimulateReplay:
    def test_long_win(self):
        """LONG alert: exit close > entry → WIN, positive P&L."""
        bars = _make_bars(10, base_close=365.0)
        # fired_at matches bars[2] (close=365.20), exit at bars[7] (close=365.70)
        alert = _make_alert_dict(
            fired_at=bars[2]["ts"],
            direction="LONG",
            current_price=bars[2]["close"],
            recommendation="TRADE",
        )
        results = simulate_replay([alert], bars, exit_bars=5)
        assert len(results) == 1
        r = results[0]
        assert r["outcome"] == "WIN"
        assert r["pnl_per_share"] > 0
        assert r["pnl_dollar"]    > 0

    def test_short_win(self):
        """SHORT alert: exit close < entry → WIN, positive P&L."""
        bars = _make_bars(10, base_close=370.0)
        # Make a descending sequence by flipping close values
        for i, bar in enumerate(bars):
            bar["close"] = 370.0 - i * 0.10
        alert = _make_alert_dict(
            fired_at=bars[2]["ts"],
            direction="SHORT",
            current_price=bars[2]["close"],  # 369.80
            recommendation="TRADE",
        )
        results = simulate_replay([alert], bars, exit_bars=5)
        assert len(results) == 1
        r = results[0]
        assert r["outcome"] == "WIN"
        assert r["pnl_per_share"] > 0

    def test_no_trade_excluded(self):
        """Alert with recommendation='NO-TRADE' must not appear in results."""
        bars = _make_bars(10)
        alert = _make_alert_dict(
            fired_at=bars[2]["ts"],
            current_price=bars[2]["close"],
            recommendation="NO-TRADE",
        )
        results = simulate_replay([alert], bars, exit_bars=5)
        assert results == []

    def test_exit_at_last_bar_when_insufficient(self):
        """trigger_idx + exit_bars > len(bars) → uses last bar as exit."""
        bars = _make_bars(5)
        # trigger at bar index 3 + exit_bars=5 would exceed 5 bars
        alert = _make_alert_dict(
            fired_at=bars[3]["ts"],
            current_price=bars[3]["close"],
            recommendation="TRADE",
        )
        results = simulate_replay([alert], bars, exit_bars=5)
        assert len(results) == 1
        assert results[0]["exit_price"] == bars[-1]["close"]

    def test_no_trigger_bar_skips_alert(self):
        """If fired_at doesn't match any bar within 90s, alert is skipped."""
        bars = _make_bars(5)
        # fired_at is 5 minutes before first bar → no match
        far_ts = bars[0]["ts"] - timedelta(minutes=5)
        alert = _make_alert_dict(
            fired_at=far_ts,
            current_price=365.0,
            recommendation="TRADE",
        )
        results = simulate_replay([alert], bars, exit_bars=5)
        assert results == []

    def test_uncertain_included(self):
        """UNCERTAIN alerts are included in replay."""
        bars = _make_bars(10)
        alert = _make_alert_dict(
            fired_at=bars[2]["ts"],
            current_price=bars[2]["close"],
            recommendation="UNCERTAIN",
        )
        results = simulate_replay([alert], bars, exit_bars=5)
        assert len(results) == 1


# ---------------------------------------------------------------------------
# TestFormatReplayReport
# ---------------------------------------------------------------------------

class TestFormatReplayReport:
    def test_empty_results_prints_no_alerts(self):
        """format_replay_report with empty results mentions no TRADE/UNCERTAIN alerts."""
        report = format_replay_report([], "2026-04-22", "TSLA", 5, total_alerts=0)
        assert "No TRADE/UNCERTAIN" in report or "No alerts" in report.lower() or "No" in report

    def test_header_contains_symbol_and_date(self):
        report = format_replay_report([], "2026-04-22", "TSLA", 5)
        assert "TSLA" in report
        assert "2026-04-22" in report

    def test_summary_win_rate_calculation(self):
        """2 WIN + 1 LOSS → '2/3 (67%)' in summary."""
        base_ts = datetime(2026, 4, 22, 6, 39)
        results = [
            {
                "id":             1,
                "fired_at":       base_ts,
                "pattern_type":   "vwap_acceptance",
                "direction":      "LONG",
                "recommendation": "TRADE",
                "entry_price":    365.0,
                "exit_price":     366.0,
                "pnl_per_share":  1.0,
                "pnl_dollar":     100.0,
                "outcome":        "WIN",
            },
            {
                "id":             2,
                "fired_at":       base_ts + timedelta(minutes=30),
                "pattern_type":   "range_breakout",
                "direction":      "LONG",
                "recommendation": "TRADE",
                "entry_price":    368.0,
                "exit_price":     369.0,
                "pnl_per_share":  1.0,
                "pnl_dollar":     100.0,
                "outcome":        "WIN",
            },
            {
                "id":             3,
                "fired_at":       base_ts + timedelta(minutes=60),
                "pattern_type":   "vwap_rejection",
                "direction":      "SHORT",
                "recommendation": "TRADE",
                "entry_price":    367.0,
                "exit_price":     367.5,
                "pnl_per_share":  -0.5,
                "pnl_dollar":     -50.0,
                "outcome":        "LOSS",
            },
        ]
        report = format_replay_report(results, "2026-04-22", "TSLA", 5, total_alerts=3)
        assert "2/3" in report
        assert "66%" in report  # int(2/3 * 100) = 66


# ---------------------------------------------------------------------------
# TestPersistOutcomes
# ---------------------------------------------------------------------------

class TestPersistOutcomes:
    def _seed_alert(self, Session, direction="LONG", fired_at=None) -> int:
        """Insert one Alert row and return its id."""
        session = Session()
        a = Alert(
            symbol="TSLA",
            fired_at=fired_at or datetime(2026, 4, 22, 6, 39),
            pattern_type="vwap_acceptance",
            direction=direction,
            reference_level=365.0,
            current_price=365.5,
            location_tag="vwap",
            acceptance_type="acceptance",
            setup_tag="pullback",
            market_state="trend",
            auction_state="mid_day",
            recommendation="TRADE",
            dry_run=0,
        )
        session.add(a)
        session.commit()
        alert_id = a.id
        session.close()
        return alert_id

    def test_persist_updates_outcome_columns(self, monkeypatch):
        """persist_outcomes writes WIN/pnl fields to the Alert row."""
        Session, _ = _in_memory_session_factory()
        import scripts.replay_alerts as ra
        monkeypatch.setattr(ra, "SessionLocal", Session)

        alert_id = self._seed_alert(Session)

        results = [{
            "id":             alert_id,
            "outcome":        "WIN",
            "pnl_per_share":  0.50,
            "pnl_dollar":     50.0,
            "exit_price":     366.0,
        }]
        n = persist_outcomes(results)
        assert n == 1

        session = Session()
        row = session.query(Alert).filter(Alert.id == alert_id).one()
        assert row.replay_outcome == "WIN"
        assert row.replay_pnl_per_share == pytest.approx(0.50)
        assert row.replay_pnl_dollar == pytest.approx(50.0)
        assert row.replay_exit_price == pytest.approx(366.0)
        session.close()

    def test_persist_is_idempotent(self, monkeypatch):
        """Re-running persist_outcomes overwrites with same values; count still == 1."""
        Session, _ = _in_memory_session_factory()
        import scripts.replay_alerts as ra
        monkeypatch.setattr(ra, "SessionLocal", Session)

        alert_id = self._seed_alert(Session)
        result = [{
            "id":             alert_id,
            "outcome":        "LOSS",
            "pnl_per_share":  -0.25,
            "pnl_dollar":     -25.0,
            "exit_price":     365.25,
        }]
        persist_outcomes(result)
        n = persist_outcomes(result)  # second call
        assert n == 1

        session = Session()
        row = session.query(Alert).filter(Alert.id == alert_id).one()
        assert row.replay_outcome == "LOSS"
        session.close()

    def test_persist_empty_returns_zero(self, monkeypatch):
        """persist_outcomes([]) returns 0 without error."""
        Session, _ = _in_memory_session_factory()
        import scripts.replay_alerts as ra
        monkeypatch.setattr(ra, "SessionLocal", Session)
        assert persist_outcomes([]) == 0

    def test_persist_skips_missing_id(self, monkeypatch):
        """Result dict without 'id' key is skipped gracefully."""
        Session, _ = _in_memory_session_factory()
        import scripts.replay_alerts as ra
        monkeypatch.setattr(ra, "SessionLocal", Session)
        results = [{"outcome": "WIN", "pnl_per_share": 1.0, "pnl_dollar": 100.0, "exit_price": 366.0}]
        n = persist_outcomes(results)
        assert n == 0


# ---------------------------------------------------------------------------
# TestBackfill
# ---------------------------------------------------------------------------

class TestBackfill:
    def _seed_two_dates(self, Session):
        """Insert alerts on two different dates and return their ids."""
        session = Session()
        ids = []
        for ts in (datetime(2026, 4, 21, 6, 39), datetime(2026, 4, 22, 6, 39)):
            a = Alert(
                symbol="TSLA", fired_at=ts, pattern_type="vwap_acceptance",
                direction="LONG", reference_level=365.0, current_price=365.5,
                location_tag="vwap", acceptance_type="acceptance",
                setup_tag="pullback", market_state="trend",
                auction_state="mid_day", recommendation="TRADE", dry_run=0,
            )
            session.add(a)
        session.commit()
        ids = [r.id for r in session.query(Alert).all()]
        session.close()
        return ids

    def test_load_alert_dates_returns_distinct_dates(self, monkeypatch):
        """_load_alert_dates returns one entry per distinct date."""
        Session, _ = _in_memory_session_factory()
        import scripts.replay_alerts as ra
        monkeypatch.setattr(ra, "SessionLocal", Session)

        self._seed_two_dates(Session)
        dates = _load_alert_dates("TSLA", "2026-01-01")
        assert len(dates) == 2

    def test_load_alert_dates_respects_since(self, monkeypatch):
        """_load_alert_dates filters out dates before --since."""
        Session, _ = _in_memory_session_factory()
        import scripts.replay_alerts as ra
        monkeypatch.setattr(ra, "SessionLocal", Session)

        self._seed_two_dates(Session)
        dates = _load_alert_dates("TSLA", "2026-04-22")
        assert len(dates) == 1
        assert "2026-04-22" in dates[0]

    def test_simulate_replay_result_includes_id(self):
        """simulate_replay results carry the alert id field for persist_outcomes."""
        bars = _make_bars(10, base_close=365.0)
        alert = _make_alert_dict(
            id=99,
            fired_at=bars[2]["ts"],
            current_price=bars[2]["close"],
            recommendation="TRADE",
        )
        results = simulate_replay([alert], bars, exit_bars=5)
        assert len(results) == 1
        assert results[0]["id"] == 99
