#!/usr/bin/env python3
"""
Backfill quantitative daily analysis JSON artifacts for all historical trading dates.

Reads data/output/journal.xlsx (trades_derived sheet), computes quantitative metrics
for each unique trading date, and saves artifacts/trading_analysis/YYYY-MM-DD.json.

Usage:
    python scripts/backfill_analysis.py [--force]

Options:
    --force     Overwrite existing JSON artifacts (default: skip existing)
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd


REPO = Path(__file__).parent.parent
JOURNAL_PATH = REPO / "data" / "output" / "journal.xlsx"
OUTPUT_DIR = REPO / "artifacts" / "trading_analysis"


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[backfill_analysis] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)


def fmt(ts) -> str:
    return pd.Timestamp(ts).strftime("%H:%M PST")


def side_stats(df, side_name: str) -> dict:
    s = df[df["side"] == side_name]
    if s.empty:
        return {"count": 0, "total_pnl": 0.0, "winners": 0, "losers": 0,
                "win_rate": 0.0, "avg_pnl": 0.0}
    winners = int((s["net_pnl"] > 0).sum())
    losers = int((s["net_pnl"] <= 0).sum())
    count = len(s)
    return {
        "count": count,
        "total_pnl": round(float(s["net_pnl"].sum()), 2),
        "winners": winners,
        "losers": losers,
        "win_rate": round(winners / count * 100, 1),
        "avg_pnl": round(float(s["net_pnl"].mean()), 2),
    }


def compute_day_metrics(date_str: str, day_df: pd.DataFrame) -> dict:
    """Compute all quantitative metrics for a single trading day."""
    day_df = day_df.sort_values("open_timestamp").reset_index(drop=True)

    net_pnl = round(float(day_df["net_pnl"].sum()), 2)
    trade_count = len(day_df)
    session_start = fmt(day_df["open_timestamp"].iloc[0])
    session_end = fmt(day_df["open_timestamp"].iloc[-1])

    cum_pnl = day_df["net_pnl"].cumsum().round(2)

    high_idx = cum_pnl.idxmax()
    low_idx = cum_pnl.idxmin()
    day_high_pnl = round(float(cum_pnl[high_idx]), 2)
    day_high_time = fmt(day_df["open_timestamp"][high_idx])
    day_low_pnl = round(float(cum_pnl[low_idx]), 2)
    day_low_time = fmt(day_df["open_timestamp"][low_idx])
    went_positive = bool((cum_pnl > 0).any())

    # Max drawdown
    cum_arr = cum_pnl.values
    max_dd = 0.0
    dd_start_i = dd_end_i = 0
    peak_i = 0
    for i in range(len(cum_arr)):
        if cum_arr[i] > cum_arr[peak_i]:
            peak_i = i
        dd = cum_arr[peak_i] - cum_arr[i]
        if dd > max_dd:
            max_dd = dd
            dd_start_i = peak_i
            dd_end_i = i

    dd_window = day_df.iloc[dd_start_i: dd_end_i + 1]
    if max_dd > 0 and not dd_window.empty:
        root_idx = dd_window["net_pnl"].idxmin()
        root_row = day_df.iloc[root_idx]
        root_cause_str = (
            f"{root_row['symbol']} {root_row['side']} {int(root_row['total_quantity'])}sh "
            f"@ {root_row['avg_entry_price']:.2f} → {root_row['avg_exit_price']:.2f} "
            f"({root_row['net_pnl']:+.2f}) at {fmt(root_row['open_timestamp'])}"
        )
    else:
        root_cause_str = "N/A"

    max_drawdown = {
        "amount": round(float(max_dd), 2),
        "start_time": fmt(day_df["open_timestamp"][dd_start_i]) if max_dd > 0 else "N/A",
        "end_time": fmt(day_df["open_timestamp"][dd_end_i]) if max_dd > 0 else "N/A",
        "root_cause": root_cause_str,
    }

    # Max run-up
    max_ru = 0.0
    ru_start_i = ru_end_i = 0
    trough_i = 0
    for i in range(len(cum_arr)):
        if cum_arr[i] < cum_arr[trough_i]:
            trough_i = i
        ru = cum_arr[i] - cum_arr[trough_i]
        if ru > max_ru:
            max_ru = ru
            ru_start_i = trough_i
            ru_end_i = i

    max_runup = {
        "amount": round(float(max_ru), 2),
        "start_time": fmt(day_df["open_timestamp"][ru_start_i]) if max_ru > 0 else "N/A",
        "end_time": fmt(day_df["open_timestamp"][ru_end_i]) if max_ru > 0 else "N/A",
    }

    # Long / Short breakdown
    long_stats = side_stats(day_df, "LONG")
    short_stats = side_stats(day_df, "SHORT")

    # Oversized positions
    oversized_rows = day_df[day_df["max_abs_position"] >= 200]
    oversized = []
    for _, r in oversized_rows.iterrows():
        oversized.append({
            "time": fmt(r["open_timestamp"]),
            "side": r["side"],
            "qty": int(r["max_abs_position"]),
            "entry_price": round(float(r["avg_entry_price"]), 4),
            "exit_price": round(float(r["avg_exit_price"]), 4),
            "pnl": round(float(r["net_pnl"]), 2),
        })

    # Opening range 6:30–7:00 PST
    or_start = pd.Timestamp(date_str + " 06:30:00")
    or_end = pd.Timestamp(date_str + " 07:00:00")
    or_df = day_df[
        (day_df["open_timestamp"] >= or_start) &
        (day_df["open_timestamp"] < or_end)
    ]
    or_trade_count = len(or_df)

    if max_dd > 0 and not or_df.empty:
        or_pnl_loss = float(or_df[or_df["net_pnl"] < 0]["net_pnl"].sum())
        dd_concentrated = bool(abs(or_pnl_loss) > (max_dd * 0.50))
    else:
        dd_concentrated = False

    orb_window_start = pd.Timestamp(date_str + " 07:00:00")
    orb_window_end = pd.Timestamp(date_str + " 07:05:00")
    orb_df = day_df[
        (day_df["open_timestamp"] >= orb_window_start) &
        (day_df["open_timestamp"] <= orb_window_end)
    ]
    orb_setup = bool(or_trade_count > 0 and not orb_df.empty)

    opening_range = {
        "trade_count": or_trade_count,
        "drawdown_concentrated": dd_concentrated,
        "orb_setup_appeared": orb_setup,
    }

    return {
        "date": date_str,
        "net_pnl": net_pnl,
        "trade_count": trade_count,
        "session_start": session_start,
        "session_end": session_end,
        "day_high_pnl": day_high_pnl,
        "day_high_time": day_high_time,
        "day_low_pnl": day_low_pnl,
        "day_low_time": day_low_time,
        "went_positive": went_positive,
        "max_drawdown": max_drawdown,
        "max_runup": max_runup,
        "long": long_stats,
        "short": short_stats,
        "oversized_positions": oversized,
        "opening_range": opening_range,
        "observations": None,  # qualitative fields require /daily_analysis LLM step
    }


def _load_all_trades_df() -> pd.DataFrame:
    """Load all trades from SQLite trades table; fall back to journal.xlsx."""
    try:
        from core_os.db.engine import SessionLocal
        from core_os.db.models import TradeRecord
        session = SessionLocal()
        try:
            rows = session.query(TradeRecord).order_by(TradeRecord.open_timestamp).all()
        finally:
            session.close()

        if rows:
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
                    "net_pnl": r.net_pnl,
                    "max_abs_position": r.max_abs_position,
                })
            df = pd.DataFrame(records)
            df["open_timestamp"] = pd.to_datetime(df["open_timestamp"])
            df["close_timestamp"] = pd.to_datetime(df["close_timestamp"])
            return df
    except Exception as e:
        _log(f"Could not load from SQLite: {e}; falling back to xlsx", error=True)

    # Fallback: xlsx
    if not JOURNAL_PATH.exists():
        return pd.DataFrame()
    try:
        df = pd.read_excel(JOURNAL_PATH, sheet_name="trades_derived")
        df["open_timestamp"] = pd.to_datetime(df["open_timestamp"])
        df["close_timestamp"] = pd.to_datetime(df["close_timestamp"])
        return df
    except Exception as e:
        _log(f"Error reading journal xlsx: {e}", error=True)
        return pd.DataFrame()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--force", action="store_true", help="Overwrite existing JSON artifacts")
    args = parser.parse_args()

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    _log("Loading trades from SQLite (with xlsx fallback)...")
    df = _load_all_trades_df()
    if df.empty:
        _log("No trades found.", error=True)
        sys.exit(1)

    trading_dates = sorted(df["open_timestamp"].dt.date.unique())
    _log(f"Found {len(trading_dates)} trading date(s).")

    results = []
    for date in trading_dates:
        date_str = date.strftime("%Y-%m-%d")
        out_path = OUTPUT_DIR / f"{date_str}.json"

        if out_path.exists() and not args.force:
            results.append((date_str, "skipped", None))
            continue

        day_df = df[df["open_timestamp"].dt.date == date].copy()
        try:
            metrics = compute_day_metrics(date_str, day_df)
            out_path.write_text(json.dumps(metrics, indent=2))
            results.append((date_str, "written", metrics["net_pnl"]))
        except Exception as e:
            results.append((date_str, f"error: {e}", None))

    # Summary
    _log(f"{'Date':<12}  {'Status':<10}  {'Net P&L':>10}")
    _log("-" * 38)
    written = skipped = errors = 0
    for date_str, status, pnl in results:
        if status == "written":
            pnl_str = f"${pnl:+.2f}" if pnl is not None else ""
            _log(f"{date_str:<12}  {'written':<10}  {pnl_str:>10}")
            written += 1
        elif status == "skipped":
            _log(f"{date_str:<12}  {'skipped':<10}  {'':>10}")
            skipped += 1
        else:
            _log(f"{date_str:<12}  {status[:10]:<10}  {'ERROR':>10}")
            errors += 1

    _log("-" * 38)
    _log(f"Written: {written}  Skipped: {skipped}  Errors: {errors}")
    if errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
