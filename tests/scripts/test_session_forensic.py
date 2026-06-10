"""
Unit tests for scripts/session_forensic.py

Tests cover:
  - _simulate_stop_at_n: stops at nth trade, returns correct P&L
  - _simulate_skip_or_stop_at_n: skips OR trades, stops at n post-OR
  - _simulate_hard_stop: stops at first threshold crossing
  - _direction_split: verdict logic (short-bias, long-bias, positive)
  - _worst_trades: ranked correctly, oversized annotation
  - _intraday_timeline: peak, low, hard stop crossing detection
  - run_session_forensic: fail-open for no trades
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from scripts.session_forensic import (
    HARD_STOP_1,
    OVERSIZE_THRESHOLD,
    TRADE_LIMIT,
    _direction_split,
    _intraday_timeline,
    _simulate_hard_stop,
    _simulate_skip_or_stop_at_n,
    _simulate_stop_at_n,
    _tag_summary,
    _worst_trades,
    run_session_forensic,
)


# ── Fixtures ─────────────────────────────────────────────────────────────────

def _make_trades(rows: list[dict]) -> pd.DataFrame:
    """Construct a minimal trades DataFrame for testing."""
    default = {
        "symbol": "TEST",
        "side": "LONG",
        "total_quantity": 100,
        "avg_entry_price": 100.0,
        "avg_exit_price": 100.0,
        "net_pnl": 0.0,
        "auction_state": "",
        "decision_quality": "",
        "location_tag": "",
        "market_state": "",
        "acceptance_type": "",
        "vwap_condition": "",
        "trade_allowed": "Y",
        "setup_quality": 0,
        "vwap_at_entry": 0.0,
    }
    records = []
    for i, row in enumerate(rows):
        base_time = pd.Timestamp(f"2026-01-15 07:{i:02d}:00")
        r = {**default, "open_timestamp": base_time, "close_timestamp": base_time, **row}
        records.append(r)
    return pd.DataFrame(records)


# ── _simulate_stop_at_n ───────────────────────────────────────────────────────

class TestSimulateStopAtN:
    def test_stops_at_n_trades(self):
        df = _make_trades([{"net_pnl": -50.0} for _ in range(20)])
        result = _simulate_stop_at_n(df, 5)
        assert result == -250.0

    def test_fewer_trades_than_n(self):
        df = _make_trades([{"net_pnl": -30.0}, {"net_pnl": -20.0}])
        result = _simulate_stop_at_n(df, 10)
        assert result == -50.0

    def test_trade_limit_constant(self):
        """stop_at_n uses TRADE_LIMIT (10) by default in the pipeline."""
        df = _make_trades([{"net_pnl": -10.0} for _ in range(15)])
        result = _simulate_stop_at_n(df, TRADE_LIMIT)
        assert result == -100.0

    def test_empty_df_returns_zero(self):
        df = _make_trades([])
        result = _simulate_stop_at_n(df, 10)
        assert result == 0.0


# ── _simulate_skip_or_stop_at_n ───────────────────────────────────────────────

class TestSimulateSkipOrStopAtN:
    def test_skips_or_trades(self):
        rows = [
            # Pre-7AM (OR trades — should be skipped)
            {"open_timestamp": pd.Timestamp("2026-01-15 06:31:00"), "net_pnl": -500.0},
            {"open_timestamp": pd.Timestamp("2026-01-15 06:45:00"), "net_pnl": -500.0},
            # Post-7AM
            {"open_timestamp": pd.Timestamp("2026-01-15 07:01:00"), "net_pnl": -10.0},
            {"open_timestamp": pd.Timestamp("2026-01-15 07:02:00"), "net_pnl": +20.0},
            {"open_timestamp": pd.Timestamp("2026-01-15 07:03:00"), "net_pnl": -5.0},
        ]
        df = _make_trades(rows)
        # Override timestamps from make_trades with explicit ones
        df["open_timestamp"] = [r["open_timestamp"] for r in rows]
        df = df.sort_values("open_timestamp").reset_index(drop=True)
        # n=3: take only 3 post-OR trades
        result = _simulate_skip_or_stop_at_n(df, 3)
        assert result == pytest.approx(-10.0 + 20.0 + (-5.0), abs=0.01)

    def test_only_or_trades_returns_zero(self):
        rows = [
            {"open_timestamp": pd.Timestamp("2026-01-15 06:31:00"), "net_pnl": -200.0},
            {"open_timestamp": pd.Timestamp("2026-01-15 06:45:00"), "net_pnl": -300.0},
        ]
        df = _make_trades(rows)
        df["open_timestamp"] = [r["open_timestamp"] for r in rows]
        df = df.sort_values("open_timestamp").reset_index(drop=True)
        result = _simulate_skip_or_stop_at_n(df, 10)
        assert result == 0.0


# ── _simulate_hard_stop ───────────────────────────────────────────────────────

class TestSimulateHardStop:
    def test_stops_at_threshold_crossing(self):
        """Should stop at the trade that first crosses -300."""
        df = _make_trades([
            {"net_pnl": -100.0},
            {"net_pnl": -100.0},
            {"net_pnl": -150.0},  # cumsum = -350 — triggers at this trade
            {"net_pnl": -100.0},  # should not be included
        ])
        result = _simulate_hard_stop(df, HARD_STOP_1)
        # cumsum after 3 trades: -350
        assert result == pytest.approx(-350.0, abs=0.01)

    def test_rule_not_triggered(self):
        """When threshold never crossed, returns full session P&L."""
        df = _make_trades([{"net_pnl": -50.0} for _ in range(5)])
        result = _simulate_hard_stop(df, HARD_STOP_1)
        # Total: -250, never crosses -300
        assert result == pytest.approx(-250.0, abs=0.01)

    def test_stops_immediately_on_first_trade(self):
        df = _make_trades([{"net_pnl": -400.0}, {"net_pnl": -100.0}])
        result = _simulate_hard_stop(df, HARD_STOP_1)
        assert result == pytest.approx(-400.0, abs=0.01)


# ── _direction_split ─────────────────────────────────────────────────────────

class TestDirectionSplit:
    def test_short_bias_verdict(self):
        rows = [{"side": "LONG", "net_pnl": 50.0}] * 5 + [
            {"side": "SHORT", "net_pnl": -200.0}] * 5
        df = _make_trades(rows)
        result = _direction_split(df)
        assert "Short bias" in result["verdict"]

    def test_long_bias_verdict(self):
        rows = [{"side": "SHORT", "net_pnl": 50.0}] * 5 + [
            {"side": "LONG", "net_pnl": -200.0}] * 5
        df = _make_trades(rows)
        result = _direction_split(df)
        assert "Long bias" in result["verdict"]

    def test_positive_session_verdict(self):
        rows = [{"side": "LONG", "net_pnl": 100.0}] * 3
        df = _make_trades(rows)
        result = _direction_split(df)
        assert result["long"]["total_pnl"] == 300.0
        assert result["long"]["winners"] == 3

    def test_counts_correct(self):
        rows = (
            [{"side": "LONG", "net_pnl": 10.0}] * 3
            + [{"side": "SHORT", "net_pnl": -5.0}] * 2
        )
        df = _make_trades(rows)
        result = _direction_split(df)
        assert result["long"]["count"] == 3
        assert result["short"]["count"] == 2


# ── _worst_trades ─────────────────────────────────────────────────────────────

class TestWorstTrades:
    def test_returns_n_worst(self):
        rows = [{"net_pnl": float(-i * 10)} for i in range(1, 11)]
        df = _make_trades(rows)
        worst = _worst_trades(df, n=5)
        assert len(worst) == 5
        assert worst[0]["pnl"] == -100.0
        assert worst[-1]["pnl"] == -60.0

    def test_oversized_annotation(self):
        rows = [
            {"net_pnl": -200.0, "total_quantity": 200},  # oversized
            {"net_pnl": -100.0, "total_quantity": 100},  # normal
        ]
        df = _make_trades(rows)
        worst = _worst_trades(df, n=2)
        assert worst[0]["oversized"] is True
        assert worst[1]["oversized"] is False

    def test_oversize_threshold(self):
        """Trades with qty > OVERSIZE_THRESHOLD get annotated."""
        rows = [
            {"net_pnl": -50.0, "total_quantity": OVERSIZE_THRESHOLD + 1},
            {"net_pnl": -40.0, "total_quantity": OVERSIZE_THRESHOLD},
        ]
        df = _make_trades(rows)
        worst = _worst_trades(df, n=2)
        # Only strictly greater than threshold gets annotation
        assert worst[0]["oversized"] is True
        assert worst[1]["oversized"] is False


# ── _intraday_timeline ────────────────────────────────────────────────────────

class TestIntradayTimeline:
    def test_peak_and_low_detected(self):
        rows = [
            {"net_pnl": 50.0},
            {"net_pnl": 50.0},   # peak at idx 1: cumsum=100
            {"net_pnl": -200.0}, # low at idx 2: cumsum=-100
        ]
        df = _make_trades(rows)
        tl = _intraday_timeline(df)
        assert tl["peak_pnl"] == 100.0
        assert tl["low_pnl"] == -100.0
        assert tl["final_pnl"] == -100.0

    def test_hard_stop_crossing_detected(self):
        rows = [{"net_pnl": -100.0} for _ in range(5)]
        df = _make_trades(rows)
        tl = _intraday_timeline(df)
        # cumsum crosses -300 at trade 3 (-300.0)
        assert tl["hard_stop_crossing"] is not None

    def test_hard_stop_not_crossed(self):
        rows = [{"net_pnl": -50.0} for _ in range(5)]
        df = _make_trades(rows)
        tl = _intraday_timeline(df)
        # Total: -250, never crosses -300
        assert tl["hard_stop_crossing"] is None

    def test_drawdown_begins_after_peak(self):
        rows = [
            {"net_pnl": 100.0},  # peak at idx 0: cumsum=100
            {"net_pnl": -10.0},  # drawdown begins
        ]
        df = _make_trades(rows)
        tl = _intraday_timeline(df)
        assert tl["drawdown_begins"] is not None


# ── run_session_forensic (fail-open) ─────────────────────────────────────────

class TestRunSessionForensicFailOpen:
    def test_no_trades_returns_graceful_message(self, tmp_path, monkeypatch):
        import scripts.session_forensic as sf
        monkeypatch.setattr(sf, "_load_trades_from_db", lambda _date: pd.DataFrame())
        journal_path = tmp_path / "journal.xlsx"
        # Create a minimal xlsx with empty trades_derived sheet
        empty_df = pd.DataFrame(columns=[
            "trade_id", "symbol", "side", "open_timestamp", "close_timestamp",
            "total_quantity", "avg_entry_price", "avg_exit_price",
            "gross_pnl", "total_commission", "total_fees", "net_pnl",
            "holding_minutes", "max_abs_position", "auction_state",
            "setup_tag", "trade_allowed", "execution_quality",
            "location_tag", "market_state", "acceptance_type",
            "setup_quality", "vwap_condition", "entry_type",
            "mistake_tag", "decision_quality", "mae", "mfe", "vwap_at_entry",
        ])
        with pd.ExcelWriter(str(journal_path), engine="openpyxl") as w:
            empty_df.to_excel(w, sheet_name="trades_derived", index=False)

        output_dir = tmp_path / "forensic_output"
        result = run_session_forensic(date(2026, 1, 15), journal_path, output_dir)
        assert "No trades found" in result
        assert "2026-01-15" in result

    def test_missing_journal_returns_graceful_message(self, tmp_path, monkeypatch):
        import scripts.session_forensic as sf
        monkeypatch.setattr(sf, "_load_trades_from_db", lambda _date: pd.DataFrame())
        missing = tmp_path / "nonexistent.xlsx"
        output_dir = tmp_path / "forensic_output"
        result = run_session_forensic(date(2026, 1, 15), missing, output_dir)
        assert "No trades found" in result

    def test_artifact_saved_on_success(self, tmp_path):
        """When trades exist, artifact is saved to output_dir."""
        journal_path = tmp_path / "journal.xlsx"
        rows = []
        for i in range(5):
            rows.append({
                "trade_id": f"T{i}", "symbol": "TEST", "side": "LONG",
                "open_timestamp": pd.Timestamp(f"2026-01-15 07:0{i}:00"),
                "close_timestamp": pd.Timestamp(f"2026-01-15 07:0{i}:30"),
                "total_quantity": 100, "avg_entry_price": 100.0,
                "avg_exit_price": 101.0, "gross_pnl": 100.0,
                "total_commission": 0, "total_fees": 0.0,
                "net_pnl": float((-1) ** i * 10),
                "holding_minutes": 1, "max_abs_position": 100,
                "auction_state": "opening", "setup_tag": "", "trade_allowed": "Y",
                "execution_quality": 3.0, "location_tag": "breakout",
                "market_state": "trend", "acceptance_type": "acceptance",
                "setup_quality": 3, "vwap_condition": "above",
                "entry_type": "", "mistake_tag": None,
                "decision_quality": "medium_quality", "mae": 0.0, "mfe": 0.0,
                "vwap_at_entry": 100.0,
            })
        df = pd.DataFrame(rows)
        with pd.ExcelWriter(str(journal_path), engine="openpyxl") as w:
            df.to_excel(w, sheet_name="trades_derived", index=False)

        output_dir = tmp_path / "forensic_output"
        result = run_session_forensic(date(2026, 1, 15), journal_path, output_dir)
        artifact = output_dir / "2026-01-15.md"
        assert artifact.exists()
        assert "Session Forensic: 2026-01-15" in artifact.read_text()


class TestTagSummaryGuards:
    """Tests for _tag_summary() guard behaviors added in WF28."""

    def _base_row(self, **kwargs):
        row = {
            "auction_state": "opening",
            "decision_quality": "high_quality",
            "location_tag": "breakout",
            "market_state": "trend",
            "acceptance_type": "acceptance",
            "vwap_condition": "above",
            "trade_allowed": "Y",
            "setup_quality": 3,
            "vwap_at_entry": 100.0,
            "avg_entry_price": 101.0,
            "net_pnl": 50.0,
        }
        row.update(kwargs)
        return row

    def test_returns_none_when_required_col_missing(self):
        """Missing required tag column → _tag_summary returns None."""
        df = pd.DataFrame([self._base_row()])
        df = df.drop(columns=["decision_quality"])
        assert _tag_summary(df) is None

    def test_does_not_raise_when_setup_quality_missing(self):
        """setup_quality is optional — tag summary still returns a dict."""
        df = pd.DataFrame([self._base_row()])
        df = df.drop(columns=["setup_quality"])
        result = _tag_summary(df)
        assert result is not None

    def test_does_not_raise_when_vwap_at_entry_missing(self):
        """vwap_at_entry absent → range stats are zero, no exception raised."""
        df = pd.DataFrame([self._base_row()])
        df = df.drop(columns=["vwap_at_entry"])
        result = _tag_summary(df)
        assert result is not None
        crit = result["criteria_breakdown"]
        range_row = next(r for r in crit if r["name"] == "Range Potential >=0.5%")
        assert range_row["pass"] == 0
        assert range_row["fail"] == 0
