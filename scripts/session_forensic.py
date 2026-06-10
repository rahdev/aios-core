#!/usr/bin/env python3
"""Session Forensic — deep post-session analysis.

Computes intraday timeline, hourly breakdown, direction split, worst trades,
rule simulations, tag summary, and data-driven observations for a given date.

Usage:
    python scripts/session_forensic.py [--date YYYY-MM-DD] [--json]

    --date  Target date (default: today)
    --json  Output raw JSON payload (for slash command use)

Can also be imported:
    from scripts.session_forensic import run_session_forensic
    text = run_session_forensic(target_date, journal_path, output_dir)
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Optional


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[session_forensic] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)

try:
    import pandas as pd
except ImportError:
    print("Missing dependency: pandas. Run: pip install pandas openpyxl", file=sys.stderr)
    sys.exit(1)

# ── Constants (configurable) ────────────────────────────────────────────────
TRADE_LIMIT = 10          # user's stated max round trips per session
OR_END_TIME = "07:00"     # opening range end (PST)
OVERSIZE_THRESHOLD = 150  # shares — trades above this get FIFO footnote
FORENSIC_THRESHOLD = 200  # abs(net_pnl) — pipeline auto-send trigger
HARD_STOP_1 = -300.0      # first hard stop simulation
HARD_STOP_2 = -500.0      # second hard stop simulation

REPO = Path(__file__).parent.parent
DEFAULT_JOURNAL = REPO / "data/output/journal.xlsx"
DEFAULT_OUTPUT_DIR = REPO / "artifacts/session_forensic"


# ── Formatting helpers ───────────────────────────────────────────────────────

def _fmt_time(ts) -> str:
    """Format timestamp to HH:MM."""
    return pd.Timestamp(ts).strftime("%H:%M")


def _fmt_pnl(val: float) -> str:
    """Format P&L with sign and 2 decimal places."""
    if val >= 0:
        return f"+${val:.2f}"
    return f"-${abs(val):.2f}"


# ── Data loading ─────────────────────────────────────────────────────────────

def _load_trades_from_db(target_date: date) -> pd.DataFrame:
    """Load trades for target_date from SQLite trades table."""
    try:
        from core_os.db.engine import SessionLocal
        from core_os.db.models import TradeRecord
        date_str = target_date.isoformat()
        session = SessionLocal()
        try:
            rows = (
                session.query(TradeRecord)
                .filter(TradeRecord.date == date_str)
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
                "trade_id": r.trade_id,
                "symbol": r.symbol,
                "side": r.direction,
                "open_timestamp": r.open_timestamp,
                "close_timestamp": r.close_timestamp,
                "total_quantity": r.total_quantity,
                "avg_entry_price": r.avg_entry_price,
                "avg_exit_price": r.avg_exit_price,
                "gross_pnl": r.gross_pnl,
                "total_commission": r.total_commission,
                "total_fees": r.total_fees,
                "net_pnl": r.net_pnl,
                "holding_minutes": r.holding_minutes,
                "auction_state": r.auction_state or "",
                "decision_quality": r.decision_quality or "",
                "location_tag": r.location_tag or "",
                "market_state": r.market_state or "",
                "acceptance_type": r.acceptance_type or "",
                "vwap_condition": r.vwap_condition or "",
                "trade_allowed": r.trade_allowed or "",
                "setup_quality": r.setup_quality if r.setup_quality is not None else 0,
                "vwap_at_entry": r.vwap_at_entry if r.vwap_at_entry is not None else 0.0,
                "setup_tag": r.setup_tag or "",
                "execution_quality": r.execution_quality or "",
                "mistake_tag": r.mistake_tag or "",
            })
        df = pd.DataFrame(records)
        df["open_timestamp"] = pd.to_datetime(df["open_timestamp"])
        df["close_timestamp"] = pd.to_datetime(df["close_timestamp"])
        return df.sort_values("open_timestamp").reset_index(drop=True)
    except Exception as e:
        _log(f"Could not load trades from SQLite: {e}", error=True)
        return pd.DataFrame()


def _load_trades(target_date: date, journal_path: Path) -> pd.DataFrame:
    """Load trades for target_date — SQLite first, fall back to journal.xlsx."""
    # Try SQLite first
    df = _load_trades_from_db(target_date)
    if not df.empty:
        return df

    # Fallback: read from xlsx (pre-migration path)
    _log("trades table empty for date; falling back to journal.xlsx")
    try:
        df_all = pd.read_excel(str(journal_path), sheet_name="trades_derived")
    except Exception as e:
        _log(f"Could not read {journal_path}: {e}", error=True)
        return pd.DataFrame()

    df_all["open_timestamp"] = pd.to_datetime(df_all["open_timestamp"])
    df_all["close_timestamp"] = pd.to_datetime(df_all["close_timestamp"])

    # Fill NaN in string columns
    str_cols = ["auction_state", "decision_quality", "location_tag", "market_state",
                "acceptance_type", "vwap_condition", "trade_allowed", "side"]
    for col in str_cols:
        if col in df_all.columns:
            df_all[col] = df_all[col].fillna("").astype(str)

    day_df = df_all[df_all["open_timestamp"].dt.date == target_date].copy()
    day_df = day_df.sort_values("open_timestamp").reset_index(drop=True)
    return day_df


# ── Section computation helpers ──────────────────────────────────────────────

def _intraday_timeline(trades_df: pd.DataFrame) -> dict:
    """Compute key inflection points in intraday P&L curve."""
    cum_pnl = trades_df["net_pnl"].cumsum().round(2)
    values = cum_pnl.values
    n = len(values)

    peak_idx = int(cum_pnl.idxmax())
    low_idx = int(cum_pnl.idxmin())

    peak_pnl = float(values[peak_idx])
    peak_time = _fmt_time(trades_df["open_timestamp"].iloc[peak_idx])

    low_pnl = float(values[low_idx])
    low_time = _fmt_time(trades_df["open_timestamp"].iloc[low_idx])

    session_open_time = _fmt_time(trades_df["open_timestamp"].iloc[0])
    final_pnl = float(values[-1])
    final_time = _fmt_time(trades_df["open_timestamp"].iloc[-1])

    # Drawdown begins: first trade after peak where cum_pnl < peak
    drawdown_begins: Optional[str] = None
    if peak_idx < n - 1:
        for i in range(peak_idx + 1, n):
            if values[i] < peak_pnl:
                drawdown_begins = _fmt_time(trades_df["open_timestamp"].iloc[i])
                break

    # First crossing of HARD_STOP_1 (-300)
    hard_stop_crossing: Optional[str] = None
    for i in range(n):
        if values[i] <= HARD_STOP_1:
            hard_stop_crossing = _fmt_time(trades_df["open_timestamp"].iloc[i])
            break

    return {
        "session_open_time": session_open_time,
        "peak_pnl": round(peak_pnl, 2),
        "peak_time": peak_time,
        "drawdown_begins": drawdown_begins,
        "hard_stop_crossing": hard_stop_crossing,
        "low_pnl": round(low_pnl, 2),
        "low_time": low_time,
        "final_pnl": round(final_pnl, 2),
        "final_time": final_time,
    }


def _hourly_breakdown(trades_df: pd.DataFrame) -> list[dict]:
    """One row per hour traded."""
    df = trades_df.copy()
    df["_hour"] = df["open_timestamp"].dt.hour

    result = []
    for hour in sorted(df["_hour"].unique()):
        hour_df = df[df["_hour"] == hour]
        total_pnl = round(float(hour_df["net_pnl"].sum()), 2)
        winners = int((hour_df["net_pnl"] > 0).sum())
        losers = int((hour_df["net_pnl"] <= 0).sum())
        oversized = int((hour_df["total_quantity"] > OVERSIZE_THRESHOLD).sum())
        next_hour = hour + 1
        result.append({
            "window": f"{hour:02d}:00-{next_hour:02d}:00",
            "trade_count": len(hour_df),
            "pnl": total_pnl,
            "winners": winners,
            "losers": losers,
            "oversized": oversized,
        })
    return result


def _direction_split(trades_df: pd.DataFrame) -> dict:
    """Long/short breakdown with verdict."""
    sides: dict[str, dict] = {}
    for side in ["LONG", "SHORT"]:
        s = trades_df[trades_df["side"] == side]
        if s.empty:
            sides[side] = {"count": 0, "total_pnl": 0.0, "winners": 0, "losers": 0}
        else:
            sides[side] = {
                "count": len(s),
                "total_pnl": round(float(s["net_pnl"].sum()), 2),
                "winners": int((s["net_pnl"] > 0).sum()),
                "losers": int((s["net_pnl"] <= 0).sum()),
            }

    long_pnl = sides["LONG"]["total_pnl"]
    short_pnl = sides["SHORT"]["total_pnl"]
    net = long_pnl + short_pnl

    if net < -50:
        if abs(short_pnl) > abs(long_pnl) and short_pnl < 0:
            verdict = "Short bias destroyed the session."
        elif abs(long_pnl) > abs(short_pnl) and long_pnl < 0:
            verdict = "Long bias destroyed the session."
        else:
            verdict = "Mixed direction with net negative result."
    elif net > 50:
        if long_pnl > 0 and short_pnl >= 0:
            verdict = "Both sides contributed to a positive session."
        elif long_pnl > 0 and abs(long_pnl) > abs(short_pnl):
            verdict = "Long side drove session gains."
        elif short_pnl > 0 and abs(short_pnl) > abs(long_pnl):
            verdict = "Short side drove session gains."
        else:
            verdict = "Net positive despite mixed directional results."
    else:
        verdict = "Flat session with mixed directional activity."

    return {
        "long": sides["LONG"],
        "short": sides["SHORT"],
        "verdict": verdict,
    }


def _worst_trades(trades_df: pd.DataFrame, n: int = 5) -> list[dict]:
    """Return n worst trades by net_pnl."""
    worst = trades_df.nsmallest(n, "net_pnl")
    result = []
    for _, row in worst.iterrows():
        qty = int(row["total_quantity"])
        result.append({
            "time": _fmt_time(row["open_timestamp"]),
            "side": str(row["side"]),
            "qty": qty,
            "oversized": qty > OVERSIZE_THRESHOLD,
            "pnl": round(float(row["net_pnl"]), 2),
        })
    return result


# ── Rule simulations ─────────────────────────────────────────────────────────

def _simulate_stop_at_n(trades_df: pd.DataFrame, n: int) -> float:
    """Simulate stopping after first n trades. Returns cumulative P&L."""
    subset = trades_df.head(n)
    if subset.empty:
        return 0.0
    return round(float(subset["net_pnl"].sum()), 2)


def _simulate_skip_or_stop_at_n(trades_df: pd.DataFrame, n: int) -> float:
    """Skip opening range trades (before OR_END_TIME), then stop after n."""
    if trades_df.empty:
        return 0.0
    target_date = trades_df["open_timestamp"].iloc[0].date()
    or_end = pd.Timestamp(f"{target_date} {OR_END_TIME}:00")
    post_or = trades_df[trades_df["open_timestamp"] >= or_end].head(n)
    if post_or.empty:
        return 0.0
    return round(float(post_or["net_pnl"].sum()), 2)


def _simulate_hard_stop(trades_df: pd.DataFrame, threshold: float) -> float:
    """Stop at first trade where cumulative P&L crosses threshold."""
    cum = 0.0
    for _, row in trades_df.iterrows():
        cum += float(row["net_pnl"])
        if cum <= threshold:
            return round(cum, 2)
    return round(cum, 2)


# ── Tag summary ──────────────────────────────────────────────────────────────

def _tag_summary(trades_df: pd.DataFrame) -> Optional[dict]:
    """Compute tag summary if A6 tags are populated. Returns None if no data."""
    _REQUIRED_TAG_COLS = {
        "auction_state", "decision_quality", "location_tag",
        "market_state", "acceptance_type", "vwap_condition",
        "trade_allowed",
    }
    _OPTIONAL_TAG_COLS = {"setup_quality"}
    missing = _REQUIRED_TAG_COLS - set(trades_df.columns)
    if missing:
        return None
    if _OPTIONAL_TAG_COLS - set(trades_df.columns):
        trades_df = trades_df.copy()
        for col in _OPTIONAL_TAG_COLS - set(trades_df.columns):
            trades_df[col] = 0

    has_tags = (
        trades_df["auction_state"].fillna("").astype(str).str.strip().ne("").any()
    )
    if not has_tags:
        return None

    total = len(trades_df)
    losing = trades_df[trades_df["net_pnl"] < 0]
    winners = trades_df[trades_df["net_pnl"] > 0]
    n_losses = len(losing)

    # Decision quality distribution
    dq_counts: dict[str, dict] = {}
    for val in ["high_quality", "medium_quality", "low_quality"]:
        count = int((trades_df["decision_quality"] == val).sum())
        dq_counts[val] = {
            "count": count,
            "pct": round(count / total * 100, 1) if total > 0 else 0.0,
        }

    # Location tag for losing trades
    location_losing: dict[str, dict] = {}
    if n_losses > 0 and "location_tag" in trades_df.columns:
        for val, grp in losing.groupby("location_tag"):
            if val and str(val) not in ("", "nan"):
                count = len(grp)
                location_losing[str(val)] = {
                    "count": count,
                    "pct": round(count / n_losses * 100, 1),
                }

    # Per-criterion setup quality breakdown
    def _pass_fail(mask: "pd.Series[bool]") -> tuple[int, int]:
        p = int(mask.sum())
        return p, total - p

    loc_mask = (
        trades_df["location_tag"].notna()
        & ~trades_df["location_tag"].isin(["mid_range", "", "nan"])
    )
    struct_mask = trades_df["market_state"].isin(["trend", "compression", "expansion"])
    acc_mask = trades_df["acceptance_type"].isin(
        ["acceptance", "rejection", "failed_breakout"]
    )
    if "vwap_at_entry" in trades_df.columns:
        vwap_pos = trades_df["vwap_at_entry"] > 0
        range_mask = vwap_pos & (
            (trades_df["avg_entry_price"] - trades_df["vwap_at_entry"]).abs()
            / trades_df["vwap_at_entry"].replace(0, float("nan"))
            >= 0.005
        ).fillna(False)
        range_total = int(vwap_pos.sum())
        range_p = int(range_mask.sum())
        range_f = range_total - range_p
    else:
        range_total = 0
        range_p = 0
        range_f = 0

    vol_mask = ~trades_df["market_state"].isin(["balance", "unclear", "", "nan"])
    vwap_align_mask = ~trades_df["vwap_condition"].isin(
        ["extended_above", "extended_below", "", "nan"]
    )

    loc_p, loc_f = _pass_fail(loc_mask)
    struct_p, struct_f = _pass_fail(struct_mask)
    acc_p, acc_f = _pass_fail(acc_mask)
    vol_p, vol_f = _pass_fail(vol_mask)
    va_p, va_f = _pass_fail(vwap_align_mask)

    criteria_breakdown = [
        {"name": "Location (not mid)",    "pass": loc_p,    "fail": loc_f},
        {"name": "Structure (clear)",      "pass": struct_p, "fail": struct_f},
        {"name": "Acceptance/Rejection",   "pass": acc_p,    "fail": acc_f},
        {"name": "Range Potential >=0.5%", "pass": range_p,  "fail": range_f,
         "note": f"(n={range_total} with VWAP)"},
        {"name": "Volatility (not bal)",   "pass": vol_p,    "fail": vol_f},
        {"name": "VWAP Alignment",         "pass": va_p,     "fail": va_f},
    ]

    winner_avg_sq = (
        round(float(winners["setup_quality"].mean()), 1) if len(winners) > 0 else 0.0
    )
    loser_avg_sq = (
        round(float(losing["setup_quality"].mean()), 1) if n_losses > 0 else 0.0
    )

    # Rule violations: trade_allowed == "N"
    viol_df = trades_df[trades_df["trade_allowed"] == "N"]
    violation_count = len(viol_df)
    violation_pnl = round(float(viol_df["net_pnl"].sum()), 2) if violation_count > 0 else 0.0

    # Quality filter: dq=high_quality AND setup_quality >= 4
    qf_df = trades_df[
        (trades_df["decision_quality"] == "high_quality")
        & (trades_df["setup_quality"] >= 4)
    ]
    quality_filter_count = len(qf_df)
    quality_filter_pnl = round(float(qf_df["net_pnl"].sum()), 2) if quality_filter_count > 0 else 0.0

    return {
        "has_tags": True,
        "decision_quality": dq_counts,
        "location_losing": location_losing,
        "n_losses": n_losses,
        "criteria_breakdown": criteria_breakdown,
        "winner_avg_sq": winner_avg_sq,
        "loser_avg_sq": loser_avg_sq,
        "violation_count": violation_count,
        "violation_pnl": violation_pnl,
        "quality_filter_count": quality_filter_count,
        "quality_filter_pnl": quality_filter_pnl,
    }


# ── Report text formatter ────────────────────────────────────────────────────

def _fmt_report(
    target_date: date,
    trades_df: pd.DataFrame,
    timeline: dict,
    hourly: list[dict],
    direction: dict,
    worst: list[dict],
    simulations: dict,
    tags: Optional[dict],
    observations: str,
) -> str:
    """Format the full plain-text forensic report."""
    net_pnl = round(float(trades_df["net_pnl"].sum()), 2)
    trade_count = len(trades_df)
    result_label = (
        "Green" if net_pnl > 200 else "Red" if net_pnl < -200 else "Flat"
    )

    lines: list[str] = []

    # ── Header ───────────────────────────────────────────────────────────────
    lines.append(f"=== Session Forensic: {target_date} ===")
    lines.append(f"Net P&L: {_fmt_pnl(net_pnl)}  ({trade_count} trades)")
    lines.append(f"Result: {result_label}")
    lines.append("")

    # ── Intraday Timeline ────────────────────────────────────────────────────
    lines.append("── Intraday Timeline ───────────────────────")
    lines.append(f"  {timeline['session_open_time']}  Session open")
    lines.append(f"  {timeline['peak_time']}  Peak: {_fmt_pnl(timeline['peak_pnl'])}")
    if timeline["drawdown_begins"]:
        lines.append(f"  {timeline['drawdown_begins']}  Drawdown begins")
    if timeline["hard_stop_crossing"]:
        lines.append(f"  {timeline['hard_stop_crossing']}  Crossed ${abs(HARD_STOP_1):.0f}")
    if timeline["low_time"] != timeline["final_time"] or timeline["low_pnl"] != timeline["final_pnl"]:
        lines.append(f"  {timeline['low_time']}  Session low: {_fmt_pnl(timeline['low_pnl'])}")
    lines.append(f"  {timeline['final_time']}  Close: {_fmt_pnl(timeline['final_pnl'])}")
    lines.append("")

    # ── Hourly Breakdown ─────────────────────────────────────────────────────
    lines.append("── Hourly Breakdown ────────────────────────")
    for h in hourly:
        pnl_str = _fmt_pnl(h["pnl"])
        lines.append(
            f"  {h['window']}  {h['trade_count']:3d} trades"
            f"  {pnl_str:>10}  W:{h['winners']:<3} L:{h['losers']:<3}"
            f"  oversized:{h['oversized']}"
        )
    lines.append("")

    # ── Direction Split ──────────────────────────────────────────────────────
    lines.append("── Direction Split ─────────────────────────")
    for side_key in ["long", "short"]:
        s = direction[side_key]
        label = side_key.upper()
        lines.append(
            f"  {label}:  {s['count']:4d} trades"
            f"  {_fmt_pnl(s['total_pnl']):>10}"
            f"   win: {s['winners']}/{s['count']}"
        )
    lines.append(f"  Verdict: {direction['verdict']}")
    lines.append("")

    # ── Worst 5 Trades ───────────────────────────────────────────────────────
    lines.append("── Worst 5 Trades ──────────────────────────")
    has_oversized_note = False
    for t in worst:
        star = "*" if t["oversized"] else " "
        if t["oversized"]:
            has_oversized_note = True
        lines.append(
            f"  {t['time']}  {t['side']:<5}  {t['qty']}sh{star}"
            f"  {_fmt_pnl(t['pnl'])}"
        )
    if has_oversized_note:
        lines.append(
            "  (* = FIFO-aggregated position, not single order)"
        )
    lines.append("")

    # ── Rule Simulations ─────────────────────────────────────────────────────
    lines.append("── Rule Simulations ────────────────────────")
    actual = simulations["actual"]
    lines.append(f"  Actual result:            {_fmt_pnl(actual)}")

    stop_n = simulations["stop_at_n"]
    delta_stop_n = round(actual - stop_n, 2)
    triggered = abs(stop_n - actual) > 0.001
    if triggered:
        lines.append(
            f"  Stop at {TRADE_LIMIT} trades (any):  "
            f"{_fmt_pnl(stop_n)}  ({_fmt_pnl(-delta_stop_n)} saved)"
        )
    else:
        lines.append(
            f"  Stop at {TRADE_LIMIT} trades (any):  "
            "Rule not triggered — session ended before limit."
        )

    skip_or = simulations["skip_or_stop_at_n"]
    delta_skip = round(actual - skip_or, 2)
    if abs(skip_or - actual) > 0.001:
        lines.append(
            f"  Skip OR, stop at {TRADE_LIMIT} after 7AM: "
            f"{_fmt_pnl(skip_or)}  ({_fmt_pnl(-delta_skip)} saved)"
        )
    else:
        lines.append(
            f"  Skip OR, stop at {TRADE_LIMIT} after 7AM: "
            "Rule not triggered."
        )

    hard1 = simulations["hard_stop_1"]
    delta_h1 = round(actual - hard1, 2)
    if abs(hard1 - actual) > 0.001:
        lines.append(
            f"  Hard stop at {_fmt_pnl(HARD_STOP_1)}:  "
            f"{_fmt_pnl(hard1)}  ({_fmt_pnl(-delta_h1)} saved)"
        )
    else:
        lines.append(
            f"  Hard stop at {_fmt_pnl(HARD_STOP_1)}:  "
            "Rule not triggered."
        )

    hard2 = simulations["hard_stop_2"]
    delta_h2 = round(actual - hard2, 2)
    if abs(hard2 - actual) > 0.001:
        lines.append(
            f"  Hard stop at {_fmt_pnl(HARD_STOP_2)}:  "
            f"{_fmt_pnl(hard2)}  ({_fmt_pnl(-delta_h2)} saved)"
        )
    else:
        lines.append(
            f"  Hard stop at {_fmt_pnl(HARD_STOP_2)}:  "
            "Rule not triggered."
        )

    # Quality filter (only if tags available)
    if tags and tags.get("has_tags"):
        qfc = tags["quality_filter_count"]
        qfp = tags["quality_filter_pnl"]
        if qfc == 0:
            lines.append("  Quality filter: 0 trades met criteria")
        else:
            delta_qf = round(qfp - actual, 2)
            lines.append(
                f"  Quality filter (dq=high + sq>=4):"
                f" {qfc} trades  {_fmt_pnl(qfp)}"
                f"  (delta: {_fmt_pnl(delta_qf)})"
            )
    lines.append("")

    # ── Tag Summary (only if A6 tags available) ──────────────────────────────
    if tags and tags.get("has_tags"):
        lines.append("── Tag Summary ─────────────────────────────")
        dq = tags["decision_quality"]
        lines.append("  Decision Quality:")
        for label in ["high_quality", "medium_quality", "low_quality"]:
            d = dq.get(label, {"count": 0, "pct": 0.0})
            lines.append(f"    {label:<18} {d['count']:3d} trades  ({d['pct']:.0f}%)")

        loc = tags["location_losing"]
        n_losses = tags["n_losses"]
        mid_count = loc.get("mid_range", {}).get("count", 0)
        show_location = n_losses > 0 and (
            mid_count >= n_losses * 0.30 if n_losses > 0 else False
        )
        if show_location:
            lines.append(f"\n  Location — losing trades ({n_losses} total):")
            for loc_val, d in sorted(loc.items(), key=lambda x: -x[1]["count"]):
                lines.append(f"    {loc_val:<20} {d['count']:3d}  ({d['pct']:.0f}%)")

        lines.append("\n  Setup Quality — per-criterion breakdown:")
        lines.append(f"  {'Criterion':<24} {'Pass':>4}  {'Fail':>4}")
        lines.append("  " + "─" * 34)
        for c in tags["criteria_breakdown"]:
            note = c.get("note", "")
            lines.append(
                f"  {c['name']:<24} {c['pass']:>4}  {c['fail']:>4}  {note}"
            )
        lines.append(
            f"\n  Winners avg score: {tags['winner_avg_sq']:.1f}"
            f"  |  Losers avg score: {tags['loser_avg_sq']:.1f}"
        )

        if tags["violation_count"] > 0:
            lines.append(
                f"\n  Rule Violations:"
                f"\n    trade_allowed=N: {tags['violation_count']} trades"
                f"  P&L={_fmt_pnl(tags['violation_pnl'])}"
            )
        lines.append("")

    # ── Observations ─────────────────────────────────────────────────────────
    lines.append("── Observations ────────────────────────────")
    for obs_line in observations.splitlines():
        lines.append(f"  {obs_line}")
    lines.append("")

    return "\n".join(lines)


def _generate_observations(
    net_pnl: float,
    timeline: dict,
    direction: dict,
    tags: Optional[dict],
) -> str:
    """Generate data-driven observations (no LLM). 2-3 sentences, ≤60 chars/line."""
    sentences: list[str] = []

    if net_pnl < -200:
        # Red day
        if timeline["peak_time"] and timeline["drawdown_begins"]:
            s1 = (
                f"Session peaked at {_fmt_pnl(timeline['peak_pnl'])} "
                f"({timeline['peak_time']}) then reversed; "
                f"drawdown began at {timeline['drawdown_begins']}."
            )
        else:
            s1 = (
                f"Session closed {_fmt_pnl(net_pnl)} with no "
                f"meaningful recovery from early losses."
            )
        sentences.append(s1)

        # Primary behavioral violation
        long_pnl = direction["long"]["total_pnl"]
        short_pnl = direction["short"]["total_pnl"]
        if abs(short_pnl) > abs(long_pnl) and short_pnl < 0:
            sentences.append(
                f"Short bias was the primary driver of losses "
                f"({_fmt_pnl(short_pnl)} on short side)."
            )
        elif abs(long_pnl) > abs(short_pnl) and long_pnl < 0:
            sentences.append(
                f"Long bias was the primary driver of losses "
                f"({_fmt_pnl(long_pnl)} on long side)."
            )
        else:
            sentences.append(
                "Both directions contributed to the loss; "
                "reduce size and stop earlier tomorrow."
            )

        if tags and tags.get("has_tags"):
            lq = tags["decision_quality"].get("low_quality", {}).get("pct", 0)
            if lq > 50:
                sentences.append(
                    f"{lq:.0f}% of trades were low_quality; "
                    "enforce quality filter before entry."
                )
        else:
            if not sentences or len(sentences) < 3:
                sentences.append(
                    "Enforce hard stop at "
                    f"{_fmt_pnl(HARD_STOP_1)} tomorrow."
                )

    elif net_pnl > 200:
        # Green day
        long_pnl = direction["long"]["total_pnl"]
        short_pnl = direction["short"]["total_pnl"]
        best_side = "long" if long_pnl > short_pnl else "short"
        best_pnl = max(long_pnl, short_pnl)
        sentences.append(
            f"{best_side.upper()} trades produced {_fmt_pnl(best_pnl)}; "
            f"directional discipline paid off today."
        )
        if tags and tags.get("has_tags"):
            hq = tags["decision_quality"].get("high_quality", {})
            hq_pct = hq.get("pct", 0)
            if hq_pct > 0:
                sentences.append(
                    f"{hq_pct:.0f}% high_quality trades; "
                    "carry this selectivity forward."
                )
        sentences.append(
            "Maintain today's discipline: honor the "
            f"{TRADE_LIMIT}-trade limit and stop when green."
        )

    else:
        # Flat day
        sentences.append(
            f"Session closed flat ({_fmt_pnl(net_pnl)}); "
            "no major behavioral violations detected."
        )
        if direction["verdict"]:
            sentences.append(direction["verdict"])

    # Wrap each sentence at 60 chars
    wrapped: list[str] = []
    for sent in sentences:
        words = sent.split()
        current = ""
        for word in words:
            if current and len(current) + 1 + len(word) > 60:
                wrapped.append(current)
                current = word
            else:
                current = (current + " " + word).strip()
        if current:
            wrapped.append(current)

    return "\n".join(wrapped)


# ── Public API ───────────────────────────────────────────────────────────────

def run_session_forensic(
    target_date: date,
    journal_path: Path,
    output_dir: Path,
) -> str:
    """Compute forensic report. Saves to output_dir/YYYY-MM-DD.md. Returns text."""
    trades_df = _load_trades(target_date, journal_path)
    if trades_df.empty:
        return f"No trades found for {target_date}."

    net_pnl = round(float(trades_df["net_pnl"].sum()), 2)
    timeline = _intraday_timeline(trades_df)
    hourly = _hourly_breakdown(trades_df)
    direction = _direction_split(trades_df)
    worst = _worst_trades(trades_df, n=5)

    actual_pnl = round(float(trades_df["net_pnl"].sum()), 2)
    simulations = {
        "actual": actual_pnl,
        "stop_at_n": _simulate_stop_at_n(trades_df, TRADE_LIMIT),
        "skip_or_stop_at_n": _simulate_skip_or_stop_at_n(trades_df, TRADE_LIMIT),
        "hard_stop_1": _simulate_hard_stop(trades_df, HARD_STOP_1),
        "hard_stop_2": _simulate_hard_stop(trades_df, HARD_STOP_2),
    }

    tags = _tag_summary(trades_df)
    observations = _generate_observations(net_pnl, timeline, direction, tags)

    report = _fmt_report(
        target_date, trades_df, timeline, hourly,
        direction, worst, simulations, tags, observations,
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = output_dir / f"{target_date}.md"
    out_path.write_text(report)

    return report


def _build_json_payload(target_date: date, journal_path: Path) -> dict:
    """Build the JSON payload of all computed sections for slash command use."""
    trades_df = _load_trades(target_date, journal_path)
    if trades_df.empty:
        return {"no_trades": True, "date": str(target_date)}

    net_pnl = round(float(trades_df["net_pnl"].sum()), 2)
    trade_count = len(trades_df)

    timeline = _intraday_timeline(trades_df)
    hourly = _hourly_breakdown(trades_df)
    direction = _direction_split(trades_df)
    worst = _worst_trades(trades_df, n=5)

    simulations = {
        "actual": net_pnl,
        "stop_at_n": _simulate_stop_at_n(trades_df, TRADE_LIMIT),
        "skip_or_stop_at_n": _simulate_skip_or_stop_at_n(trades_df, TRADE_LIMIT),
        "hard_stop_1": _simulate_hard_stop(trades_df, HARD_STOP_1),
        "hard_stop_2": _simulate_hard_stop(trades_df, HARD_STOP_2),
    }

    tags = _tag_summary(trades_df)

    return {
        "date": str(target_date),
        "net_pnl": net_pnl,
        "trade_count": trade_count,
        "result": "Green" if net_pnl > 200 else "Red" if net_pnl < -200 else "Flat",
        "timeline": timeline,
        "hourly_breakdown": hourly,
        "direction_split": direction,
        "worst_trades": worst,
        "simulations": simulations,
        "tags": tags,
        "constants": {
            "trade_limit": TRADE_LIMIT,
            "or_end_time": OR_END_TIME,
            "oversize_threshold": OVERSIZE_THRESHOLD,
            "hard_stop_1": HARD_STOP_1,
            "hard_stop_2": HARD_STOP_2,
        },
    }


# ── CLI ──────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="Session Forensic analysis")
    parser.add_argument("--date", default=None, help="Target date YYYY-MM-DD")
    parser.add_argument(
        "--json", action="store_true", dest="json_mode",
        help="Output raw JSON payload for slash command use",
    )
    parser.add_argument(
        "--journal",
        default=str(DEFAULT_JOURNAL),
        help="Path to journal.xlsx",
    )
    parser.add_argument(
        "--output-dir",
        default=str(DEFAULT_OUTPUT_DIR),
        help="Output directory for artifact",
    )
    args = parser.parse_args()

    if args.date:
        try:
            target_date = date.fromisoformat(args.date)
        except ValueError:
            _log(f"Error: --date must be in YYYY-MM-DD format (got: {args.date})", error=True)
            sys.exit(1)
    else:
        target_date = date.today()

    journal_path = Path(args.journal)
    output_dir = Path(args.output_dir)

    if args.json_mode:
        payload = _build_json_payload(target_date, journal_path)
        print(json.dumps(payload, indent=2))
        return

    text = run_session_forensic(target_date, journal_path, output_dir)
    print(text)
    if not text.startswith("No trades"):
        artifact = output_dir / f"{target_date}.md"
        _log(f"Artifact saved: {artifact}")


if __name__ == "__main__":
    main()
