"""Unit tests for compute_pattern_edge() in scripts/compute_edge_table.py."""
import json
import sys
from datetime import datetime
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core_os.db.engine import Base
from core_os.db.models import Alert
from scripts.compute_edge_table import MIN_PATTERN_SAMPLE, compute_pattern_edge


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_engine_and_session():
    eng = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(eng)
    Session = sessionmaker(bind=eng)
    return eng, Session


def _make_alert(session, pattern_type: str, direction: str,
                outcome: str, pnl_per_share: float,
                fired_at: datetime | None = None) -> Alert:
    a = Alert(
        symbol="TSLA",
        fired_at=fired_at or datetime(2026, 4, 22, 6, 39),
        pattern_type=pattern_type,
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
        replay_outcome=outcome,
        replay_pnl_per_share=pnl_per_share,
        replay_pnl_dollar=pnl_per_share * 100,
        replay_exit_price=365.5 + pnl_per_share,
    )
    session.add(a)
    return a


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestComputePatternEdge:
    def test_empty_table_returns_empty_entries(self, tmp_path):
        """No alerts with outcomes → entries dict is empty."""
        _, Session = _make_engine_and_session()
        session = Session()
        result = compute_pattern_edge(session=session, output_dir=tmp_path)
        session.close()
        assert result["entries"] == {}
        assert result["n_total_outcomes"] == 0

    def test_insufficient_data_below_min_sample(self, tmp_path):
        """Fewer than MIN_PATTERN_SAMPLE alerts → INSUFFICIENT_DATA."""
        _, Session = _make_engine_and_session()
        session = Session()
        n = MIN_PATTERN_SAMPLE - 1
        for _ in range(n):
            _make_alert(session, "vwap_acceptance", "LONG", "WIN", 0.50)
        session.commit()

        result = compute_pattern_edge(session=session, output_dir=tmp_path)
        session.close()

        entry = result["entries"]["vwap_acceptance_LONG"]
        assert entry["edge_signal"] == "INSUFFICIENT_DATA"
        assert entry["n"] == n
        assert entry["win_rate"] is None
        assert entry["expectancy"] is None

    def test_positive_edge_when_win_rate_and_expectancy_positive(self, tmp_path):
        """Enough alerts with majority wins and positive expectancy → POSITIVE_EDGE."""
        _, Session = _make_engine_and_session()
        session = Session()
        # 12 wins, 3 losses → 80% win rate; positive expectancy
        for _ in range(12):
            _make_alert(session, "vwap_acceptance", "LONG", "WIN", 0.50)
        for _ in range(3):
            _make_alert(session, "vwap_acceptance", "LONG", "LOSS", -0.20)
        session.commit()

        result = compute_pattern_edge(session=session, output_dir=tmp_path)
        session.close()

        entry = result["entries"]["vwap_acceptance_LONG"]
        assert entry["edge_signal"] == "POSITIVE_EDGE"
        assert entry["win_rate"] > 0.5
        assert entry["expectancy"] > 0

    def test_negative_edge_when_win_rate_and_expectancy_negative(self, tmp_path):
        """Majority losses with negative expectancy → NEGATIVE_EDGE."""
        _, Session = _make_engine_and_session()
        session = Session()
        # 4 wins, 11 losses → ~27% win rate; negative expectancy
        for _ in range(4):
            _make_alert(session, "range_breakout", "SHORT", "WIN", 0.30)
        for _ in range(11):
            _make_alert(session, "range_breakout", "SHORT", "LOSS", -0.50)
        session.commit()

        result = compute_pattern_edge(session=session, output_dir=tmp_path)
        session.close()

        entry = result["entries"]["range_breakout_SHORT"]
        assert entry["edge_signal"] == "NEGATIVE_EDGE"
        assert entry["win_rate"] < 0.5
        assert entry["expectancy"] < 0

    def test_uncertain_when_conflicting_signals(self, tmp_path):
        """High win rate but negative expectancy → UNCERTAIN (mixed signals)."""
        _, Session = _make_engine_and_session()
        session = Session()
        # 12 small wins, 3 big losses → high win rate but negative expectancy
        for _ in range(12):
            _make_alert(session, "vwap_reclaim", "LONG", "WIN", 0.05)
        for _ in range(3):
            _make_alert(session, "vwap_reclaim", "LONG", "LOSS", -2.00)
        session.commit()

        result = compute_pattern_edge(session=session, output_dir=tmp_path)
        session.close()

        entry = result["entries"]["vwap_reclaim_LONG"]
        assert entry["edge_signal"] == "UNCERTAIN"

    def test_multiple_pattern_keys_grouped_independently(self, tmp_path):
        """Two pattern+direction combos produce independent entries."""
        _, Session = _make_engine_and_session()
        session = Session()
        # vwap_acceptance LONG — sufficient, positive edge
        for _ in range(15):
            _make_alert(session, "vwap_acceptance", "LONG", "WIN", 0.50)
        # range_breakout SHORT — insufficient data
        for _ in range(5):
            _make_alert(session, "range_breakout", "SHORT", "WIN", 0.30)
        session.commit()

        result = compute_pattern_edge(session=session, output_dir=tmp_path)
        session.close()

        assert "vwap_acceptance_LONG" in result["entries"]
        assert "range_breakout_SHORT" in result["entries"]
        assert result["entries"]["vwap_acceptance_LONG"]["edge_signal"] == "POSITIVE_EDGE"
        assert result["entries"]["range_breakout_SHORT"]["edge_signal"] == "INSUFFICIENT_DATA"

    def test_ignores_alerts_without_outcome(self, tmp_path):
        """Alerts where replay_outcome IS NULL are not counted."""
        _, Session = _make_engine_and_session()
        session = Session()
        # Add alert without outcome
        a = Alert(
            symbol="TSLA", fired_at=datetime(2026, 4, 22, 6, 39),
            pattern_type="vwap_acceptance", direction="LONG",
            reference_level=365.0, current_price=365.5,
            location_tag="vwap", acceptance_type="acceptance",
            setup_tag="pullback", market_state="trend",
            auction_state="mid_day", recommendation="TRADE", dry_run=0,
            replay_outcome=None,  # no outcome
        )
        session.add(a)
        session.commit()

        result = compute_pattern_edge(session=session, output_dir=tmp_path)
        session.close()

        assert result["n_total_outcomes"] == 0
        assert result["entries"] == {}

    def test_saves_json_to_output_dir(self, tmp_path):
        """compute_pattern_edge writes pattern_edge.json to output_dir (via PATTERN_EDGE_PATH)."""
        import scripts.compute_edge_table as cet
        original_path = cet.PATTERN_EDGE_PATH
        cet.PATTERN_EDGE_PATH = tmp_path / "pattern_edge.json"

        try:
            _, Session = _make_engine_and_session()
            session = Session()
            for _ in range(15):
                _make_alert(session, "vwap_acceptance", "LONG", "WIN", 0.50)
            session.commit()
            compute_pattern_edge(session=session, output_dir=tmp_path)
            session.close()

            assert (tmp_path / "pattern_edge.json").exists()
            data = json.loads((tmp_path / "pattern_edge.json").read_text())
            assert "entries" in data
            assert "generated_at" in data
        finally:
            cet.PATTERN_EDGE_PATH = original_path

    def test_n_total_outcomes_count(self, tmp_path):
        """n_total_outcomes reflects all alerts with non-null replay_outcome."""
        _, Session = _make_engine_and_session()
        session = Session()
        for _ in range(5):
            _make_alert(session, "vwap_acceptance", "LONG", "WIN", 0.50)
        for _ in range(3):
            _make_alert(session, "vwap_acceptance", "LONG", "LOSS", -0.20)
        session.commit()

        result = compute_pattern_edge(session=session, output_dir=tmp_path)
        session.close()

        assert result["n_total_outcomes"] == 8
