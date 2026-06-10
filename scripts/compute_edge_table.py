#!/usr/bin/env python3
"""Compute Edge Table — historical edge analysis from tagged trades.

Reads tagged trades from the SQLite trades table (Mar 5 2026+ only), computes
expectancy, win rate, and edge signals for all tag combinations up to depth 3,
and saves results to artifacts/edge_table/edge_table.json.

Falls back to journal.xlsx if the trades table is empty (pre-migration).

Usage:
    python scripts/compute_edge_table.py [--journal PATH] [--output-dir PATH] [--json]

    --journal    Path to journal.xlsx (fallback only; default: data/output/journal.xlsx)
    --output-dir Output directory (default: artifacts/edge_table)
    --json       Output JSON payload to stdout (for slash command use)

Can also be imported:
    from scripts.compute_edge_table import run_compute_edge_table, lookup_edge
"""
from __future__ import annotations

import argparse
import itertools
import json
import sys
import warnings
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Optional

try:
    import pandas as pd
except ImportError:
    print("Missing dependency: pandas. Run: pip install pandas openpyxl", file=sys.stderr)
    sys.exit(1)

from core_os.safety.kill_switch import is_kill_switch_active
from core_os.audit.audit_log import AuditLogger
from core_os.utils.hashing import hash_dict
from core_os.schemas.validate import validate

# ── Constants ─────────────────────────────────────────────────────────────────

CUTOFF_DATE = "2026-03-05"   # Only trades from this date forward have bar-dependent tags
MIN_SAMPLE_N = 20            # Below this n: edge_signal = INSUFFICIENT_DATA
TAG_COLUMNS = [
    "auction_state", "setup_tag", "location_tag", "market_state",
    "acceptance_type", "decision_quality", "entry_type", "vwap_condition",
]
DEPTH3_TRIPLES = [           # Only these WF17-relevant triples at depth 3
    ("auction_state", "setup_tag", "location_tag"),
    ("setup_tag", "location_tag", "market_state"),
    ("setup_tag", "location_tag", "acceptance_type"),
    ("auction_state", "location_tag", "market_state"),
]

REPO = Path(__file__).resolve().parent.parent
DEFAULT_JOURNAL = REPO / "data/output/journal.xlsx"
DEFAULT_OUTPUT_DIR = REPO / "artifacts/edge_table"
PATTERN_EDGE_PATH = REPO / "artifacts/edge_table/pattern_edge.json"
MIN_PATTERN_SAMPLE = 15   # Minimum alerts with outcomes to compute pattern edge


# ── Data Loading ──────────────────────────────────────────────────────────────

def _load_tagged_trades_from_db() -> pd.DataFrame:
    """Load tagged trades from SQLite trades table, filtered to >= CUTOFF_DATE."""
    try:
        from core_os.db.engine import SessionLocal
        from core_os.db.models import TradeRecord
        session = SessionLocal()
        try:
            rows = (
                session.query(TradeRecord)
                .filter(TradeRecord.date >= CUTOFF_DATE)
                .order_by(TradeRecord.open_timestamp)
                .all()
            )
        finally:
            session.close()

        if not rows:
            return pd.DataFrame()

        records = []
        for r in rows:
            records.append({
                "open_timestamp": r.open_timestamp,
                "close_timestamp": r.close_timestamp,
                "trade_id": r.trade_id,
                "symbol": r.symbol,
                "side": r.direction,
                "net_pnl": r.net_pnl,
                "auction_state": r.auction_state or "",
                "setup_tag": r.setup_tag or "",
                "location_tag": r.location_tag or "",
                "market_state": r.market_state or "",
                "acceptance_type": r.acceptance_type or "",
                "decision_quality": r.decision_quality or "",
                "entry_type": r.entry_type or "",
                "vwap_condition": r.vwap_condition or "",
                "trade_allowed": r.trade_allowed or "Y",
            })
        df = pd.DataFrame(records)
        try:
            df["open_timestamp"] = pd.to_datetime(df["open_timestamp"])
        except Exception as e:
            warnings.warn(f"Could not parse open_timestamp from DB: {e}")
            return pd.DataFrame()
        return df.reset_index(drop=True)

    except Exception as e:
        warnings.warn(f"Could not load trades from SQLite: {e}")
        return pd.DataFrame()


def _load_tagged_trades(journal_path: Path) -> pd.DataFrame:
    """Load tagged trades — SQLite first, fall back to journal.xlsx."""
    # Try SQLite first
    df = _load_tagged_trades_from_db()
    if not df.empty:
        return df

    # Fallback: read from xlsx (pre-migration path)
    warnings.warn(
        "trades table empty or unavailable; falling back to journal.xlsx. "
        "Run migrate_journal_to_sqlite.py to populate SQLite."
    )
    try:
        df = pd.read_excel(str(journal_path), sheet_name="trades_derived")
    except Exception as e:
        warnings.warn(f"Could not read {journal_path}: {e}")
        return pd.DataFrame()

    try:
        df["open_timestamp"] = pd.to_datetime(df["open_timestamp"])
    except Exception as e:
        warnings.warn(f"Could not parse open_timestamp: {e}")
        return pd.DataFrame()

    # Filter: only trades from CUTOFF_DATE forward
    df = df[df["open_timestamp"] >= pd.Timestamp(CUTOFF_DATE)]

    # Fill NaN tag columns with empty string
    for col in TAG_COLUMNS:
        if col in df.columns:
            df[col] = df[col].fillna("").astype(str)
        else:
            df[col] = ""

    # Ensure net_pnl and trade_allowed columns exist
    if "net_pnl" not in df.columns:
        df["net_pnl"] = 0.0
    if "trade_allowed" not in df.columns:
        df["trade_allowed"] = "Y"

    return df.reset_index(drop=True)


# ── Edge Entry Computation ────────────────────────────────────────────────────

def _compute_edge_entry(group_df: pd.DataFrame, tags_dict: dict, depth: int) -> dict:
    """Compute one edge record for a group of trades sharing the same tag values."""
    n = len(group_df)
    expectancy = round(float(group_df["net_pnl"].mean()), 2)
    win_rate = round(len(group_df[group_df["net_pnl"] > 0]) / n * 100, 1) if n > 0 else 0.0
    std = round(float(group_df["net_pnl"].std()), 2) if n > 1 else 0.0
    ci95_half_width = round(1.96 * std / (n ** 0.5), 2) if n > 1 else 0.0
    total_pnl = round(float(group_df["net_pnl"].sum()), 2)

    key = "|".join(f"{k}={v}" for k, v in sorted(tags_dict.items()))

    # edge_signal logic (evaluate in order)
    if n < MIN_SAMPLE_N:
        edge_signal = "INSUFFICIENT_DATA"
    elif ci95_half_width > abs(expectancy):
        edge_signal = "UNCERTAIN"
    elif expectancy > 0:
        edge_signal = "POSITIVE_EDGE"
    elif expectancy < 0:
        edge_signal = "NEGATIVE_EDGE"
    else:
        edge_signal = "NEUTRAL"

    note = ""
    if edge_signal == "INSUFFICIENT_DATA":
        note = f"n={n} below threshold of {MIN_SAMPLE_N}"

    return {
        "key": key,
        "tags": tags_dict,
        "depth": depth,
        "n": n,
        "expectancy": expectancy,
        "win_rate": win_rate,
        "std": std,
        "ci95_half_width": ci95_half_width,
        "total_pnl": total_pnl,
        "edge_signal": edge_signal,
        "note": note,
    }


# ── Computation Functions ─────────────────────────────────────────────────────

def _compute_marginals(df: pd.DataFrame) -> list[dict]:
    """Compute depth-1 edge entries for each tag column."""
    entries: list[dict] = []
    for col in TAG_COLUMNS:
        if col not in df.columns:
            continue
        for value, group_df in df.groupby(col):
            if value == "":
                continue
            tags_dict = {col: value}
            entries.append(_compute_edge_entry(group_df, tags_dict, depth=1))
    return entries


def _compute_pairs(df: pd.DataFrame) -> list[dict]:
    """Compute depth-2 edge entries for all pairs of tag columns."""
    entries: list[dict] = []
    for col_a, col_b in itertools.combinations(TAG_COLUMNS, 2):
        if col_a not in df.columns or col_b not in df.columns:
            continue
        for (val_a, val_b), group_df in df.groupby([col_a, col_b]):
            if val_a == "" or val_b == "":
                continue
            tags_dict = {col_a: val_a, col_b: val_b}
            entries.append(_compute_edge_entry(group_df, tags_dict, depth=2))
    return entries


def _compute_depth3_triples(df: pd.DataFrame) -> list[dict]:
    """Compute depth-3 edge entries for WF17-relevant triples."""
    entries: list[dict] = []
    for triple in DEPTH3_TRIPLES:
        cols = list(triple)
        missing = [c for c in cols if c not in df.columns]
        if missing:
            continue
        for group_vals, group_df in df.groupby(cols):
            if any(v == "" for v in group_vals):
                continue
            tags_dict = dict(zip(cols, group_vals))
            entries.append(_compute_edge_entry(group_df, tags_dict, depth=3))
    return entries


def _compute_time_of_day(df: pd.DataFrame) -> list[dict]:
    """Compute per-30-minute-bucket P&L stats for trading hours 06:30–13:00."""
    if df.empty:
        return []

    result_df = df.copy()

    # Floor to 30-minute buckets using PST-aware timestamps
    result_df["_bucket"] = result_df["open_timestamp"].dt.floor("30min")
    result_df["_bucket_str"] = result_df["_bucket"].dt.strftime("%H:%M")

    # Only include buckets within trading hours 06:30–13:00
    result_df["_hour"] = result_df["open_timestamp"].dt.hour
    result_df["_minute"] = result_df["open_timestamp"].dt.minute

    # 06:30 = 6*60+30=390, 13:00 = 13*60=780
    result_df["_time_min"] = result_df["_hour"] * 60 + result_df["_minute"]
    result_df = result_df[
        (result_df["_time_min"] >= 390) & (result_df["_time_min"] < 780)
    ]

    rows: list[dict] = []
    for bucket_str, grp in result_df.groupby("_bucket_str"):
        n = len(grp)
        if n == 0:
            continue
        expectancy = round(float(grp["net_pnl"].mean()), 2)
        win_rate = round(len(grp[grp["net_pnl"] > 0]) / n * 100, 1)
        total_pnl = round(float(grp["net_pnl"].sum()), 2)
        rows.append({
            "bucket": bucket_str,
            "n": n,
            "expectancy": expectancy,
            "win_rate": win_rate,
            "total_pnl": total_pnl,
        })

    rows.sort(key=lambda x: x["bucket"])
    return rows


def _compute_compliance_trend(df: pd.DataFrame) -> list[dict]:
    """Compute per-day compliance rate and P&L."""
    if df.empty:
        return []

    result_df = df.copy()
    result_df["_date"] = result_df["open_timestamp"].dt.date

    rows: list[dict] = []
    for trade_date, grp in result_df.groupby("_date"):
        total = len(grp)
        violations = int((grp["trade_allowed"] == "N").sum())
        compliance_rate = round((total - violations) / total * 100, 1) if total > 0 else 100.0
        net_pnl = round(float(grp["net_pnl"].sum()), 2)
        rows.append({
            "date": str(trade_date),
            "total": total,
            "violations": violations,
            "compliance_rate": compliance_rate,
            "net_pnl": net_pnl,
        })

    rows.sort(key=lambda x: x["date"])
    return rows


def _compute_drawdown_trend(df: pd.DataFrame) -> list[dict]:
    """Compute per-day max drawdown and net P&L."""
    if df.empty:
        return []

    result_df = df.copy()
    result_df["_date"] = result_df["open_timestamp"].dt.date

    rows: list[dict] = []
    for trade_date, grp in result_df.groupby("_date"):
        grp_sorted = grp.sort_values("open_timestamp")
        cum_pnl = grp_sorted["net_pnl"].cumsum().values
        net_pnl = round(float(grp_sorted["net_pnl"].sum()), 2)

        # Max drawdown: peak-to-trough from peak onwards
        max_drawdown = 0.0
        if len(cum_pnl) > 1:
            peak = cum_pnl[0]
            for val in cum_pnl:
                if val > peak:
                    peak = val
                drawdown = peak - val
                if drawdown > max_drawdown:
                    max_drawdown = drawdown
        max_drawdown = round(float(max_drawdown), 2)

        rows.append({
            "date": str(trade_date),
            "max_drawdown": max_drawdown,
            "net_pnl": net_pnl,
        })

    rows.sort(key=lambda x: x["date"])
    return rows


# ── Edge Table Assembly ───────────────────────────────────────────────────────

def _build_edge_table(all_entries: list[dict]) -> dict:
    """Build the entries dict and summary from all edge entries."""
    entries = {entry["key"]: entry for entry in all_entries}

    n_positive = sum(1 for e in entries.values() if e["edge_signal"] == "POSITIVE_EDGE")
    n_negative = sum(1 for e in entries.values() if e["edge_signal"] == "NEGATIVE_EDGE")
    n_uncertain = sum(1 for e in entries.values() if e["edge_signal"] == "UNCERTAIN")
    n_insufficient = sum(1 for e in entries.values() if e["edge_signal"] == "INSUFFICIENT_DATA")

    summary = {
        "n_entries_total": len(entries),
        "n_positive_edge": n_positive,
        "n_negative_edge": n_negative,
        "n_uncertain": n_uncertain,
        "n_insufficient": n_insufficient,
    }

    return {"entries": entries, "summary": summary}


# ── Public Lookup Function (WF17 interface) ───────────────────────────────────

def lookup_edge(edge_table: dict, query_tags: dict) -> Optional[dict]:
    """
    WF17 calls this at alert time to retrieve edge data for a live setup.

    Searches from highest depth to depth 1, returning the first match found.
    Returns None if no match found at any depth.
    """
    entries = edge_table.get("entries", {})
    sorted_items = sorted(query_tags.items())
    for depth in range(len(sorted_items), 0, -1):
        for combo in itertools.combinations(sorted_items, depth):
            key = "|".join(f"{k}={v}" for k, v in combo)
            if key in entries:
                return entries[key]
    return None


# ── Report Formatter ──────────────────────────────────────────────────────────

def _fmt_report(
    output_dict: dict,
    n_tagged_trades: int,
) -> str:
    """Format a human-readable summary report."""
    summary = output_dict["summary"]
    lines: list[str] = []

    lines.append(f"=== Edge Table: {output_dict['generated_at'][:10]} ===")
    lines.append(f"Tagged trades (>= {output_dict['data_cutoff']}): {n_tagged_trades}")
    lines.append(f"Total entries: {summary['n_entries_total']}")
    lines.append(f"  POSITIVE_EDGE:     {summary['n_positive_edge']}")
    lines.append(f"  NEGATIVE_EDGE:     {summary['n_negative_edge']}")
    lines.append(f"  UNCERTAIN:         {summary['n_uncertain']}")
    lines.append(f"  INSUFFICIENT_DATA: {summary['n_insufficient']}")
    lines.append("")

    # Top 5 positive edge entries
    positive_entries = [
        e for e in output_dict["entries"].values()
        if e["edge_signal"] == "POSITIVE_EDGE"
    ]
    positive_entries.sort(key=lambda x: x["expectancy"], reverse=True)
    if positive_entries:
        lines.append("── Top POSITIVE_EDGE (by expectancy) ──────")
        for e in positive_entries[:5]:
            lines.append(
                f"  {e['key'][:50]}"
                f"\n    n={e['n']}  E={e['expectancy']}  WR={e['win_rate']}%"
            )
        lines.append("")

    # Time of day summary
    tod = output_dict.get("time_of_day", [])
    if tod:
        lines.append("── Time-of-Day P&L ─────────────────────────")
        for b in tod:
            lines.append(
                f"  {b['bucket']}  n={b['n']}  E={b['expectancy']}  "
                f"WR={b['win_rate']}%  Total={b['total_pnl']}"
            )
        lines.append("")

    return "\n".join(lines)


# ── Main Orchestration ────────────────────────────────────────────────────────

def run_compute_edge_table(journal_path: Path, output_dir: Path) -> str:
    """Compute edge table. Saves artifacts. Returns human-readable report text."""

    # Kill switch check
    if is_kill_switch_active():
        return "KILL SWITCH ACTIVE — aborting edge table computation."

    audit_logger = AuditLogger(domain="trading")

    # Build input snapshot
    input_data = {
        "journal_path": str(journal_path),
        "cutoff_date": CUTOFF_DATE,
        "min_sample_n": MIN_SAMPLE_N,
        "tag_columns": TAG_COLUMNS,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    input_hash = hash_dict(input_data)
    audit_logger.save_input(input_data, input_hash)
    audit_logger.log("edge_table_start", {"input_hash": input_hash[:12]})

    # Always compute pattern edge first — independent of tagged trades.
    # This ensures pattern_edge.json is generated even when no manual tagged
    # trades exist yet (the exact bootstrap scenario WF30 is designed to fix).
    pattern_edge_text = ""
    try:
        pattern_edge_result = compute_pattern_edge(output_dir=output_dir)
        pattern_error = pattern_edge_result.get("error")
        if pattern_error:
            audit_logger.log("pattern_edge_error", {"error": str(pattern_error)})
        else:
            n_pattern = len(pattern_edge_result.get("entries", {}))
            audit_logger.log("pattern_edge_computed", {"n_pattern_keys": n_pattern})
            pattern_edge_path = output_dir / "pattern_edge.json"
            pattern_edge_text = f"  {pattern_edge_path}\n"
    except Exception as exc:  # pragma: no cover — fail-open
        audit_logger.log("pattern_edge_error", {"error": str(exc)})

    # Load tagged trades
    tagged_df = _load_tagged_trades(journal_path)
    if tagged_df.empty:
        audit_logger.log("edge_table_start", {"result": "no_tagged_trades"})
        suffix = f"\nPattern edge:\n{pattern_edge_text}" if pattern_edge_text else ""
        return f"No tagged trades found.{suffix}"

    n_tagged_trades = len(tagged_df)

    # Compute all sections
    marginals = _compute_marginals(tagged_df)
    pairs = _compute_pairs(tagged_df)
    triples = _compute_depth3_triples(tagged_df)
    all_entries = marginals + pairs + triples

    time_of_day = _compute_time_of_day(tagged_df)
    compliance_trend = _compute_compliance_trend(tagged_df)
    drawdown_trend = _compute_drawdown_trend(tagged_df)

    audit_logger.log("edge_table_computed", {"n_entries": len(all_entries)})

    # Build edge table
    edge_data = _build_edge_table(all_entries)

    # Assemble full output dict matching schema
    generated_at = datetime.now(timezone.utc).isoformat()
    output_dict: dict = {
        "generated_at": generated_at,
        "data_cutoff": CUTOFF_DATE,
        "n_tagged_trades": n_tagged_trades,
        "min_sample_threshold": MIN_SAMPLE_N,
        "tag_columns": TAG_COLUMNS,
        "entries": edge_data["entries"],
        "time_of_day": time_of_day,
        "compliance_trend": compliance_trend,
        "drawdown_trend": drawdown_trend,
        "summary": edge_data["summary"],
    }

    # Schema validation gate
    is_valid, error = validate(output_dict, "edge_table")
    if not is_valid:
        audit_logger.log("schema_validation_fail", {"error": str(error)})
        return f"Schema validation failed: {error}"
    audit_logger.log("schema_validation_pass", {"n_entries": len(output_dict["entries"])})

    # Write artifacts
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "edge_table.json"
    md_path = output_dir / f"{date.today().isoformat()}.md"

    json_path.write_text(json.dumps(output_dict, indent=2, default=str))
    report_text = _fmt_report(output_dict, n_tagged_trades)
    md_path.write_text(report_text)

    audit_logger.log("edge_table_saved", {
        "paths": [str(json_path), str(md_path)]
    })
    audit_logger.log("edge_table_complete", {
        "n_tagged_trades": n_tagged_trades,
        "n_entries": edge_data["summary"]["n_entries_total"],
    })

    report_text += f"\nArtifacts saved:\n  {json_path}\n  {md_path}\n"
    if pattern_edge_text:
        report_text += pattern_edge_text

    return report_text


def _build_json_payload(journal_path: Path) -> dict:
    """Build JSON payload for slash command use."""
    if is_kill_switch_active():
        return {"error": "KILL SWITCH ACTIVE — aborting edge table computation."}

    tagged_df = _load_tagged_trades(journal_path)
    if tagged_df.empty:
        return {"error": "No tagged trades found."}

    n_tagged_trades = len(tagged_df)
    marginals = _compute_marginals(tagged_df)
    pairs = _compute_pairs(tagged_df)
    triples = _compute_depth3_triples(tagged_df)
    all_entries = marginals + pairs + triples

    time_of_day = _compute_time_of_day(tagged_df)
    compliance_trend = _compute_compliance_trend(tagged_df)
    drawdown_trend = _compute_drawdown_trend(tagged_df)
    edge_data = _build_edge_table(all_entries)

    generated_at = datetime.now(timezone.utc).isoformat()
    output_dict: dict = {
        "generated_at": generated_at,
        "data_cutoff": CUTOFF_DATE,
        "n_tagged_trades": n_tagged_trades,
        "min_sample_threshold": MIN_SAMPLE_N,
        "tag_columns": TAG_COLUMNS,
        "entries": edge_data["entries"],
        "time_of_day": time_of_day,
        "compliance_trend": compliance_trend,
        "drawdown_trend": drawdown_trend,
        "summary": edge_data["summary"],
    }

    is_valid, error = validate(output_dict, "edge_table")
    if not is_valid:
        return {"error": f"Schema validation failed: {error}"}

    return output_dict


# ── Pattern Edge (from alert replay outcomes) ─────────────────────────────────

def compute_pattern_edge(session=None, output_dir: Optional[Path] = None) -> dict:
    """Compute edge statistics from replayed alert outcomes grouped by pattern_type + direction.

    Reads from alerts table where replay_outcome IS NOT NULL.
    Groups by pattern_type + direction; applies MIN_PATTERN_SAMPLE guard.
    Saves results to artifacts/edge_table/pattern_edge.json.

    Edge signal thresholds (same as tag-based edge table):
        n < MIN_PATTERN_SAMPLE                    → INSUFFICIENT_DATA
        expectancy > 0 and win_rate > 0.5         → POSITIVE_EDGE
        expectancy < 0 and win_rate < 0.5         → NEGATIVE_EDGE
        otherwise                                  → UNCERTAIN

    Returns the pattern_edge dict (also saves to JSON). Fail-open on DB errors.
    """
    from core_os.db.engine import SessionLocal as _SessionLocal
    from core_os.db.models import Alert

    if output_dir is None:
        output_dir = DEFAULT_OUTPUT_DIR

    close_session = False
    if session is None:
        session = _SessionLocal()
        close_session = True

    try:
        rows = (
            session.query(Alert)
            .filter(Alert.replay_outcome.isnot(None))
            .all()
        )
    except Exception as e:
        if close_session:
            session.close()
        return {"error": f"DB query failed: {e}", "entries": {}}
    finally:
        if close_session:
            session.close()

    # Group by pattern_type + direction
    groups: dict[str, list] = {}
    for row in rows:
        key = f"{row.pattern_type}_{row.direction}"
        groups.setdefault(key, []).append(row)

    entries: dict[str, dict] = {}
    for key, alerts in groups.items():
        n = len(alerts)
        if n < MIN_PATTERN_SAMPLE:
            entries[key] = {
                "pattern_key":  key,
                "n":            n,
                "edge_signal":  "INSUFFICIENT_DATA",
                "win_rate":     None,
                "expectancy":   None,
            }
            continue

        wins = sum(1 for a in alerts if a.replay_outcome == "WIN")
        win_rate = wins / n
        expectancy = sum(
            a.replay_pnl_per_share for a in alerts if a.replay_pnl_per_share is not None
        ) / n

        if expectancy > 0 and win_rate > 0.5:
            edge_signal = "POSITIVE_EDGE"
        elif expectancy < 0 and win_rate < 0.5:
            edge_signal = "NEGATIVE_EDGE"
        else:
            edge_signal = "UNCERTAIN"

        entries[key] = {
            "pattern_key":  key,
            "n":            n,
            "edge_signal":  edge_signal,
            "win_rate":     round(win_rate, 4),
            "expectancy":   round(expectancy, 4),
        }

    pattern_edge = {
        "generated_at":       datetime.now(timezone.utc).isoformat(),
        "min_pattern_sample": MIN_PATTERN_SAMPLE,
        "n_total_outcomes":   len(rows),
        "entries":            entries,
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    pattern_edge_path = output_dir / "pattern_edge.json"
    pattern_edge_path.write_text(json.dumps(pattern_edge, indent=2, default=str))

    return pattern_edge


# ── CLI ───────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="Compute edge table from tagged trades")
    parser.add_argument("--journal", type=Path, default=DEFAULT_JOURNAL)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--json", action="store_true", help="Output JSON payload to stdout")
    args = parser.parse_args()

    if is_kill_switch_active():
        print("KILL SWITCH ACTIVE — aborting.")
        sys.exit(1)

    if args.json:
        payload = _build_json_payload(args.journal)
        print(json.dumps(payload, indent=2, default=str))
        return

    result = run_compute_edge_table(args.journal, args.output_dir)
    print(result)


if __name__ == "__main__":
    main()
