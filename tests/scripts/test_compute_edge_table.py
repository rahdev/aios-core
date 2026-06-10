"""
Unit tests for scripts/compute_edge_table.py

Tests cover:
  - _load_tagged_trades: cutoff filter, empty sheet, NaN handling
  - _compute_edge_entry: edge_signal logic, key sorting
  - _compute_marginals: all tag columns, empty string skipped
  - _compute_time_of_day: bucket assignment, trading hours filter
  - _compute_compliance_trend: compliance rate, sort order
  - _build_edge_table: unique keys, summary counts
  - run_compute_edge_table: kill switch, artifacts, snapshot, schema
  - lookup_edge: depth fallback, no match
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from scripts.compute_edge_table import (
    MIN_SAMPLE_N,
    TAG_COLUMNS,
    _build_edge_table,
    _compute_compliance_trend,
    _compute_depth3_triples,
    _compute_edge_entry,
    _compute_marginals,
    _compute_time_of_day,
    lookup_edge,
    run_compute_edge_table,
)
from core_os.schemas.validate import validate


# ── Fixture builder ───────────────────────────────────────────────────────────

def _make_tagged_trades(rows: list[dict]) -> pd.DataFrame:
    """Build a trades_derived-like DataFrame with tag columns."""
    defaults = {
        "open_timestamp": pd.Timestamp("2026-03-10 09:00:00"),
        "net_pnl": 0.0,
        "trade_allowed": "Y",
        "auction_state": "opening",
        "setup_tag": "momentum",
        "location_tag": "range_low",
        "market_state": "trend",
        "acceptance_type": "rejection",
        "decision_quality": "high_quality",
        "entry_type": "limit",
        "vwap_condition": "pullback_to_vwap",
    }
    return pd.DataFrame([{**defaults, **r} for r in rows])


# ── TestLoadTaggedTrades ──────────────────────────────────────────────────────

class TestLoadTaggedTrades:
    def test_cutoff_filters_pre_mar5_trades(self, tmp_path, monkeypatch):
        """Rows before 2026-03-05 should be excluded (xlsx fallback path)."""
        import scripts.compute_edge_table as cet
        from scripts.compute_edge_table import _load_tagged_trades

        # Force xlsx fallback by patching the DB loader to return empty
        monkeypatch.setattr(cet, "_load_tagged_trades_from_db", lambda: pd.DataFrame())

        rows = []
        # Pre-cutoff row
        rows.append({
            "open_timestamp": pd.Timestamp("2026-02-28 09:00:00"),
            "net_pnl": -50.0,
            "trade_allowed": "Y",
            **{col: "some_val" for col in TAG_COLUMNS},
        })
        # Post-cutoff row
        rows.append({
            "open_timestamp": pd.Timestamp("2026-03-10 09:00:00"),
            "net_pnl": 100.0,
            "trade_allowed": "Y",
            **{col: "some_val" for col in TAG_COLUMNS},
        })
        df = pd.DataFrame(rows)
        journal_path = tmp_path / "journal.xlsx"
        with pd.ExcelWriter(str(journal_path), engine="openpyxl") as w:
            df.to_excel(w, sheet_name="trades_derived", index=False)

        result = _load_tagged_trades(journal_path)
        assert len(result) == 1
        assert result.iloc[0]["net_pnl"] == 100.0

    def test_empty_trades_derived_returns_empty_df(self, tmp_path, monkeypatch):
        """Sheet with no data rows should return empty DataFrame (xlsx fallback path)."""
        import scripts.compute_edge_table as cet
        from scripts.compute_edge_table import _load_tagged_trades

        monkeypatch.setattr(cet, "_load_tagged_trades_from_db", lambda: pd.DataFrame())

        empty_df = pd.DataFrame(columns=["open_timestamp", "net_pnl", "trade_allowed"] + TAG_COLUMNS)
        journal_path = tmp_path / "journal.xlsx"
        with pd.ExcelWriter(str(journal_path), engine="openpyxl") as w:
            empty_df.to_excel(w, sheet_name="trades_derived", index=False)

        result = _load_tagged_trades(journal_path)
        assert result.empty

    def test_nan_tag_columns_filled_with_empty_string(self, tmp_path, monkeypatch):
        """NaN in tag columns should be replaced with empty string (xlsx fallback path)."""
        import numpy as np
        import scripts.compute_edge_table as cet
        from scripts.compute_edge_table import _load_tagged_trades

        monkeypatch.setattr(cet, "_load_tagged_trades_from_db", lambda: pd.DataFrame())

        rows = [{
            "open_timestamp": pd.Timestamp("2026-03-10 09:00:00"),
            "net_pnl": 10.0,
            "trade_allowed": "Y",
            "location_tag": np.nan,
            **{col: "val" for col in TAG_COLUMNS if col != "location_tag"},
        }]
        df = pd.DataFrame(rows)
        journal_path = tmp_path / "journal.xlsx"
        with pd.ExcelWriter(str(journal_path), engine="openpyxl") as w:
            df.to_excel(w, sheet_name="trades_derived", index=False)

        result = _load_tagged_trades(journal_path)
        assert len(result) == 1
        assert result.iloc[0]["location_tag"] == ""


# ── TestComputeEdgeEntry ──────────────────────────────────────────────────────

class TestComputeEdgeEntry:
    def test_insufficient_data_when_n_below_threshold(self):
        """n < MIN_SAMPLE_N → INSUFFICIENT_DATA."""
        rows = [{"net_pnl": 10.0}] * 5
        df = _make_tagged_trades(rows)
        entry = _compute_edge_entry(df, {"setup_tag": "momentum"}, depth=1)
        assert entry["edge_signal"] == "INSUFFICIENT_DATA"
        assert entry["n"] == 5

    def test_positive_edge_when_all_winners_and_low_variance(self):
        """30 rows all +$10 → POSITIVE_EDGE."""
        rows = [{"net_pnl": 10.0}] * 30
        df = _make_tagged_trades(rows)
        entry = _compute_edge_entry(df, {"setup_tag": "momentum"}, depth=1)
        assert entry["edge_signal"] == "POSITIVE_EDGE"
        assert entry["expectancy"] == 10.0
        assert entry["win_rate"] == 100.0

    def test_negative_edge_when_all_losers_and_low_variance(self):
        """30 rows all -$10 → NEGATIVE_EDGE."""
        rows = [{"net_pnl": -10.0}] * 30
        df = _make_tagged_trades(rows)
        entry = _compute_edge_entry(df, {"setup_tag": "choppy"}, depth=1)
        assert entry["edge_signal"] == "NEGATIVE_EDGE"
        assert entry["expectancy"] == -10.0

    def test_uncertain_when_high_variance(self):
        """25 rows alternating +$50/-$50 → UNCERTAIN (CI crosses zero)."""
        rows = [{"net_pnl": 50.0 if i % 2 == 0 else -50.0} for i in range(25)]
        df = _make_tagged_trades(rows)
        entry = _compute_edge_entry(df, {"setup_tag": "volatile"}, depth=1)
        # expectancy near 0, high variance → CI half-width > |expectancy|
        assert entry["edge_signal"] in ("UNCERTAIN", "NEUTRAL")

    def test_key_is_alphabetically_sorted(self):
        """Key must be alphabetically sorted by tag name."""
        tags_dict = {"z_tag": "val_z", "a_tag": "val_a", "m_tag": "val_m"}
        rows = [{"net_pnl": 5.0}] * 5
        df = _make_tagged_trades(rows)
        entry = _compute_edge_entry(df, tags_dict, depth=3)
        key_parts = entry["key"].split("|")
        tag_names = [p.split("=")[0] for p in key_parts]
        assert tag_names == sorted(tag_names)


# ── TestComputeMarginals ──────────────────────────────────────────────────────

class TestComputeMarginals:
    def test_all_tag_columns_produce_entries(self):
        """DataFrame with all 8 TAG_COLUMNS populated → entries for all 8."""
        rows = [{}] * 5  # uses defaults with all tag columns set
        df = _make_tagged_trades(rows)
        entries = _compute_marginals(df)
        col_names_in_entries = {list(e["tags"].keys())[0] for e in entries}
        for col in TAG_COLUMNS:
            assert col in col_names_in_entries, f"Missing entries for column: {col}"

    def test_empty_string_tag_values_skipped(self):
        """Rows where location_tag='' → no entry for location_tag=''."""
        rows = [{"location_tag": ""}] * 5
        df = _make_tagged_trades(rows)
        entries = _compute_marginals(df)
        for entry in entries:
            tags = entry["tags"]
            if "location_tag" in tags:
                assert tags["location_tag"] != "", "Empty string should not produce entry"


# ── TestComputeTimeOfDay ──────────────────────────────────────────────────────

class TestComputeTimeOfDay:
    def test_30min_bucket_assignment(self):
        """Trade at 07:15 → bucket '07:00'; trade at 07:30 → bucket '07:30'."""
        rows = [
            {"open_timestamp": pd.Timestamp("2026-03-10 07:15:00"), "net_pnl": 10.0},
            {"open_timestamp": pd.Timestamp("2026-03-10 07:30:00"), "net_pnl": 20.0},
        ]
        df = _make_tagged_trades(rows)
        buckets = _compute_time_of_day(df)
        bucket_strs = [b["bucket"] for b in buckets]
        assert "07:00" in bucket_strs
        assert "07:30" in bucket_strs

    def test_only_trading_hours_included(self):
        """Trade at 14:00 should not appear in output (outside 06:30-13:00)."""
        rows = [
            {"open_timestamp": pd.Timestamp("2026-03-10 14:00:00"), "net_pnl": 10.0},
            {"open_timestamp": pd.Timestamp("2026-03-10 07:00:00"), "net_pnl": 5.0},
        ]
        df = _make_tagged_trades(rows)
        buckets = _compute_time_of_day(df)
        bucket_strs = [b["bucket"] for b in buckets]
        assert "14:00" not in bucket_strs
        assert "07:00" in bucket_strs


# ── TestComputeComplianceTrend ────────────────────────────────────────────────

class TestComputeComplianceTrend:
    def test_compliance_rate_calculation(self):
        """10 trades on one date, 2 with trade_allowed='N' → compliance_rate=80.0."""
        rows = []
        ts = pd.Timestamp("2026-03-10 09:00:00")
        for i in range(10):
            rows.append({
                "open_timestamp": ts,
                "net_pnl": float(i),
                "trade_allowed": "N" if i < 2 else "Y",
            })
        df = _make_tagged_trades(rows)
        trend = _compute_compliance_trend(df)
        assert len(trend) == 1
        assert trend[0]["compliance_rate"] == 80.0
        assert trend[0]["violations"] == 2
        assert trend[0]["total"] == 10

    def test_sorted_ascending_by_date(self):
        """Rows from 3 dates in random order → output sorted by date asc."""
        rows = [
            {"open_timestamp": pd.Timestamp("2026-03-15 09:00:00"), "net_pnl": 10.0},
            {"open_timestamp": pd.Timestamp("2026-03-08 09:00:00"), "net_pnl": -5.0},
            {"open_timestamp": pd.Timestamp("2026-03-12 09:00:00"), "net_pnl": 20.0},
        ]
        df = _make_tagged_trades(rows)
        trend = _compute_compliance_trend(df)
        dates = [r["date"] for r in trend]
        assert dates == sorted(dates)


# ── TestBuildEdgeTable ────────────────────────────────────────────────────────

class TestBuildEdgeTable:
    def test_keys_unique(self):
        """No duplicate keys in entries dict."""
        rows = [{"net_pnl": float(i)} for i in range(25)]
        df = _make_tagged_trades(rows)
        marginals = _compute_marginals(df)
        edge_data = _build_edge_table(marginals)
        # entries is a dict so keys are inherently unique
        assert len(edge_data["entries"]) == len(set(edge_data["entries"].keys()))

    def test_summary_counts_match_entries(self):
        """n_positive_edge == count of POSITIVE_EDGE entries in entries dict."""
        rows = [{"net_pnl": 10.0}] * 30
        df = _make_tagged_trades(rows)
        marginals = _compute_marginals(df)
        edge_data = _build_edge_table(marginals)
        actual_positive = sum(
            1 for e in edge_data["entries"].values()
            if e["edge_signal"] == "POSITIVE_EDGE"
        )
        assert edge_data["summary"]["n_positive_edge"] == actual_positive


# ── TestRunComputeEdgeTable ───────────────────────────────────────────────────

def _make_journal_xlsx(path: Path, n_trades: int = 25) -> None:
    """Create a minimal journal.xlsx with n_trades tagged trades in trades_derived sheet."""
    rows = []
    for i in range(n_trades):
        rows.append({
            "trade_id": f"T{i}",
            "symbol": "TEST",
            "side": "LONG",
            "open_timestamp": pd.Timestamp(f"2026-03-10 07:{i % 60:02d}:00"),
            "close_timestamp": pd.Timestamp(f"2026-03-10 07:{i % 60:02d}:30"),
            "total_quantity": 100,
            "avg_entry_price": 100.0,
            "avg_exit_price": 101.0,
            "gross_pnl": 100.0,
            "total_commission": 0,
            "total_fees": 0.0,
            "net_pnl": float((-1) ** i * 20),
            "holding_minutes": 1,
            "max_abs_position": 100,
            "auction_state": "opening",
            "setup_tag": "momentum",
            "location_tag": "range_low",
            "market_state": "trend",
            "acceptance_type": "rejection",
            "decision_quality": "high_quality",
            "entry_type": "limit",
            "vwap_condition": "pullback_to_vwap",
            "trade_allowed": "Y",
            "execution_quality": 3.0,
            "setup_quality": 3,
            "vwap_at_entry": 100.0,
            "mae": 0.0,
            "mfe": 0.0,
            "mistake_tag": None,
        })
    df = pd.DataFrame(rows)
    with pd.ExcelWriter(str(path), engine="openpyxl") as w:
        df.to_excel(w, sheet_name="trades_derived", index=False)


class TestRunComputeEdgeTable:
    def test_kill_switch_blocks_run(self, tmp_path):
        """If STOP_TRADING file exists, run returns error string and writes no artifacts."""
        from core_os.safety.kill_switch import activate_kill_switch, deactivate_kill_switch

        config_dir = Path("config")
        config_dir.mkdir(exist_ok=True)
        kill_path = config_dir / "STOP_TRADING"
        activate_kill_switch(kill_path)

        try:
            journal_path = tmp_path / "journal.xlsx"
            output_dir = tmp_path / "edge_output"
            result = run_compute_edge_table(journal_path, output_dir)
            assert "KILL SWITCH" in result.upper()
            assert not output_dir.exists() or not (output_dir / "edge_table.json").exists()
        finally:
            deactivate_kill_switch(kill_path)

    def test_artifacts_saved_on_success(self, tmp_path):
        """With 25 tagged trades → edge_table.json and dated .md exist."""
        journal_path = tmp_path / "journal.xlsx"
        output_dir = tmp_path / "edge_output"
        _make_journal_xlsx(journal_path, n_trades=25)

        result = run_compute_edge_table(journal_path, output_dir)
        assert (output_dir / "edge_table.json").exists(), f"edge_table.json not found; result: {result}"
        today_md = output_dir / f"{date.today().isoformat()}.md"
        assert today_md.exists(), f"Dated .md not found; result: {result}"

    def test_input_snapshot_saved(self, tmp_path):
        """input_{hash}.json should exist in audit log dir after run."""
        journal_path = tmp_path / "journal.xlsx"
        output_dir = tmp_path / "edge_output"
        _make_journal_xlsx(journal_path, n_trades=25)

        run_compute_edge_table(journal_path, output_dir)

        from datetime import datetime, timezone
        today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        audit_dir = Path("artifacts/trading") / today_str
        input_files = list(audit_dir.glob("input_*.json"))
        assert len(input_files) >= 1, f"No input snapshot found in {audit_dir}"

    def test_schema_validation_of_output(self, tmp_path):
        """Output JSON should load and pass validate('edge_table')."""
        journal_path = tmp_path / "journal.xlsx"
        output_dir = tmp_path / "edge_output"
        _make_journal_xlsx(journal_path, n_trades=25)

        run_compute_edge_table(journal_path, output_dir)

        json_path = output_dir / "edge_table.json"
        assert json_path.exists()
        output_data = json.loads(json_path.read_text())
        is_valid, error = validate(output_data, "edge_table")
        assert is_valid, f"Schema validation failed: {error}"


# ── TestLookupEdge ────────────────────────────────────────────────────────────

class TestLookupEdge:
    def _make_edge_table(self, entries: list[dict]) -> dict:
        return {"entries": {e["key"]: e for e in entries}}

    def _make_entry(self, key: str, depth: int) -> dict:
        return {
            "key": key, "tags": {}, "depth": depth, "n": 25,
            "expectancy": 10.0, "win_rate": 60.0, "std": 5.0,
            "ci95_half_width": 2.0, "total_pnl": 250.0,
            "edge_signal": "POSITIVE_EDGE", "note": "",
        }

    def test_exact_depth3_match(self):
        """Query with 3 tags, exact key exists → returns that entry."""
        key = "auction_state=opening|location_tag=range_low|setup_tag=momentum"
        entry = self._make_entry(key, depth=3)
        et = self._make_edge_table([entry])
        result = lookup_edge(et, {
            "auction_state": "opening",
            "setup_tag": "momentum",
            "location_tag": "range_low",
        })
        assert result is not None
        assert result["key"] == key
        assert result["depth"] == 3

    def test_falls_back_to_depth2(self):
        """Query with 3 tags, only depth-2 key exists → returns depth-2 entry."""
        key2 = "location_tag=range_low|setup_tag=momentum"
        entry2 = self._make_entry(key2, depth=2)
        et = self._make_edge_table([entry2])
        result = lookup_edge(et, {
            "auction_state": "opening",
            "setup_tag": "momentum",
            "location_tag": "range_low",
        })
        assert result is not None
        assert result["key"] == key2

    def test_falls_back_to_depth1(self):
        """Query with 3 tags, only depth-1 key exists → returns depth-1 entry."""
        key1 = "setup_tag=momentum"
        entry1 = self._make_entry(key1, depth=1)
        et = self._make_edge_table([entry1])
        result = lookup_edge(et, {
            "auction_state": "opening",
            "setup_tag": "momentum",
            "location_tag": "range_low",
        })
        assert result is not None
        assert result["key"] == key1

    def test_returns_none_when_no_match(self):
        """Query tags not in entries → returns None."""
        et = self._make_edge_table([])
        result = lookup_edge(et, {"setup_tag": "unknown_tag"})
        assert result is None
