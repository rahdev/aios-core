#!/usr/bin/env python3
"""Replay a day's setup_detector alerts against bar data; compute hypothetical P&L.

Usage:
    python scripts/replay_alerts.py [--date YYYY-MM-DD] [--symbol TSLA] [--exit-bars 5]
    python scripts/replay_alerts.py --backfill --since YYYY-MM-DD [--symbol TSLA] [--exit-bars 5]

Defaults: today's date, TSLA, 5 bars.

Output:
    - Prints formatted replay table to stdout
    - Saves report to artifacts/alert_replay/YYYY-MM-DD.md
    - Persists replay_outcome, replay_pnl_per_share, replay_pnl_dollar, replay_exit_price
      to the alerts table (idempotent — re-running overwrites with same values)
"""

import argparse
import sys
from datetime import date, datetime, timedelta
from pathlib import Path


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[replay_alerts] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from sqlalchemy import and_, func

from core_os.db.engine import SessionLocal
from core_os.db.models import Alert, Bar

REPO = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------

def _load_alerts(date_str: str, symbol: str) -> list[dict]:
    """Query alerts table for given date and symbol. Returns list of dicts."""
    try:
        day_start = datetime.strptime(date_str, "%Y-%m-%d")
        day_end   = day_start + timedelta(days=1)
        with SessionLocal() as session:
            rows = (
                session.query(Alert)
                .filter(
                    and_(
                        Alert.symbol   == symbol,
                        Alert.fired_at >= day_start,
                        Alert.fired_at <  day_end,
                    )
                )
                .order_by(Alert.fired_at)
                .all()
            )
            return [
                {
                    "id":              r.id,
                    "symbol":          r.symbol,
                    "fired_at":        r.fired_at,
                    "pattern_type":    r.pattern_type,
                    "direction":       r.direction,
                    "reference_level": r.reference_level,
                    "current_price":   r.current_price,
                    "location_tag":    r.location_tag,
                    "acceptance_type": r.acceptance_type,
                    "setup_tag":       r.setup_tag,
                    "market_state":    r.market_state,
                    "auction_state":   r.auction_state,
                    "edge_signal":     r.edge_signal,
                    "expectancy":      r.expectancy,
                    "win_rate":        r.win_rate,
                    "recommendation":  r.recommendation,
                    "dry_run":         r.dry_run,
                }
                for r in rows
            ]
    except Exception as e:
        _log(f"WARNING: could not load alerts: {e}", error=True)
        return []


def _load_bars_for_replay(date_str: str, symbol: str) -> list[dict]:
    """Query bars table for given date and symbol, sorted by timestamp."""
    try:
        day_start = datetime.strptime(date_str, "%Y-%m-%d")
        day_end   = day_start + timedelta(days=1)
        with SessionLocal() as session:
            rows = (
                session.query(Bar)
                .filter(
                    and_(
                        Bar.symbol    == symbol,
                        Bar.timestamp >= day_start,
                        Bar.timestamp <  day_end,
                    )
                )
                .order_by(Bar.timestamp)
                .all()
            )
            return [
                {
                    "ts":     r.timestamp,
                    "open":   r.open,
                    "high":   r.high,
                    "low":    r.low,
                    "close":  r.close,
                    "volume": r.volume,
                }
                for r in rows
            ]
    except Exception as e:
        _log(f"WARNING: could not load bars: {e}", error=True)
        return []


def _load_alert_dates(symbol: str, since_str: str) -> list[str]:
    """Return distinct YYYY-MM-DD dates with alerts for symbol >= since_str."""
    try:
        since_dt = datetime.strptime(since_str, "%Y-%m-%d")
        with SessionLocal() as session:
            rows = (
                session.query(func.date(Alert.fired_at).label("alert_date"))
                .filter(
                    and_(
                        Alert.symbol   == symbol,
                        Alert.fired_at >= since_dt,
                    )
                )
                .distinct()
                .order_by("alert_date")
                .all()
            )
            return [r.alert_date for r in rows]
    except Exception as e:
        _log(f"WARNING: could not load alert dates: {e}", error=True)
        return []


# ---------------------------------------------------------------------------
# Replay logic
# ---------------------------------------------------------------------------

def _find_trigger_bar_index(bars: list[dict], fired_at: datetime) -> int | None:
    """Return index of bar whose ts is closest to fired_at, within 90 seconds."""
    best_idx  = None
    best_diff = None
    for i, bar in enumerate(bars):
        diff = abs((bar["ts"] - fired_at).total_seconds())
        if best_diff is None or diff < best_diff:
            best_diff = diff
            best_idx  = i
    if best_diff is not None and best_diff <= 90:
        return best_idx
    return None


def simulate_replay(alerts: list[dict], bars: list[dict], exit_bars: int) -> list[dict]:
    """Simulate hypothetical trade outcomes for TRADE and UNCERTAIN alerts.

    Returns list of result dicts, one per replayed alert.
    Alerts with recommendation == 'NO-TRADE' are excluded.
    """
    results = []
    for alert in alerts:
        if alert["recommendation"] == "NO-TRADE":
            continue

        trigger_idx = _find_trigger_bar_index(bars, alert["fired_at"])
        if trigger_idx is None:
            continue  # no matching bar — skip

        entry_price = alert["current_price"]

        exit_idx = min(trigger_idx + exit_bars, len(bars) - 1)
        exit_bar  = bars[exit_idx]
        exit_price = exit_bar["close"]

        direction = alert["direction"]
        if direction == "LONG":
            pnl_per_share = exit_price - entry_price
        else:  # SHORT
            pnl_per_share = entry_price - exit_price

        pnl_dollar = pnl_per_share * 100

        if pnl_per_share > 0:
            outcome = "WIN"
        elif pnl_per_share < 0:
            outcome = "LOSS"
        else:
            outcome = "FLAT"

        results.append({
            "id":             alert["id"],
            "fired_at":       alert["fired_at"],
            "pattern_type":   alert["pattern_type"],
            "direction":      direction,
            "recommendation": alert["recommendation"],
            "entry_price":    entry_price,
            "exit_price":     exit_price,
            "pnl_per_share":  pnl_per_share,
            "pnl_dollar":     pnl_dollar,
            "outcome":        outcome,
        })

    return results


def persist_outcomes(results: list[dict]) -> int:
    """Update alerts table with replay outcomes. Returns count of rows updated.

    Idempotent — re-running overwrites with same values.
    Skips results with no alert id (shouldn't happen but safe).
    """
    if not results:
        return 0
    updated = 0
    try:
        with SessionLocal() as session:
            for r in results:
                alert_id = r.get("id")
                if alert_id is None:
                    continue
                n = (
                    session.query(Alert)
                    .filter(Alert.id == alert_id)
                    .update({
                        "replay_outcome":       r["outcome"],
                        "replay_pnl_per_share": r["pnl_per_share"],
                        "replay_pnl_dollar":    r["pnl_dollar"],
                        "replay_exit_price":    r["exit_price"],
                    })
                )
                updated += n
            session.commit()
    except Exception as e:
        _log(f"WARNING: could not persist outcomes: {e}", error=True)
    return updated


# ---------------------------------------------------------------------------
# Report formatting
# ---------------------------------------------------------------------------

def format_replay_report(
    results: list[dict],
    date_str: str,
    symbol: str,
    exit_bars: int,
    total_alerts: int = 0,
) -> str:
    """Return formatted replay report as a string."""
    header = (
        f"=== Alert Replay: {symbol}  {date_str} ===\n"
        f"Exit bars: {exit_bars}  (~{exit_bars} minutes after alert)\n"
    )

    if not results:
        return header + f"\nNo TRADE/UNCERTAIN alerts replayed for {symbol} on {date_str}."

    # Column header
    col_header = (
        f"\n  {'Time':<6}  {'Pattern':<22} {'Dir':<6} {'Rec':<10}"
        f" {'Entry':>7} {'Exit':>7} {'P&L/sh':>7}  {'$P&L(100sh)':>12}  Result\n"
        + "  " + "-" * 90
    )

    rows = []
    for r in results:
        time_str  = r["fired_at"].strftime("%H:%M")
        pnl_sign  = "+" if r["pnl_per_share"] >= 0 else ""
        dollar_sign = "+" if r["pnl_dollar"] >= 0 else ""
        row = (
            f"  {time_str:<6}  {r['pattern_type']:<22} {r['direction']:<6} {r['recommendation']:<10}"
            f" {r['entry_price']:>7.2f} {r['exit_price']:>7.2f}"
            f" {pnl_sign}{r['pnl_per_share']:>6.2f}"
            f"  {dollar_sign}${abs(r['pnl_dollar']):>9.2f}"
            f"  {r['outcome']}"
        )
        rows.append(row)

    wins    = sum(1 for r in results if r["outcome"] == "WIN")
    losses  = sum(1 for r in results if r["outcome"] == "LOSS")
    total   = len(results)
    hypo_pnl = sum(r["pnl_dollar"] for r in results)
    win_pct  = int(wins / total * 100) if total > 0 else 0

    hypo_sign = "+" if hypo_pnl >= 0 else ""

    summary = (
        f"\nSummary\n"
        f"  Alerts fired:      {total_alerts}\n"
        f"  TRADE alerts:      {total}\n"
        f"  Hypothetical P&L:  {hypo_sign}${hypo_pnl:.2f}  (100 shares per alert)\n"
        f"  Win rate:          {wins}/{total} ({win_pct}%)"
    )

    return header + col_header + "\n" + "\n".join(rows) + "\n" + summary


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Replay setup_detector alerts against bar data")
    parser.add_argument("--date",      default=date.today().isoformat(), help="YYYY-MM-DD")
    parser.add_argument("--symbol",    default="TSLA")
    parser.add_argument("--exit-bars", type=int, default=5,
                        help="Number of bars after alert to use as exit")
    parser.add_argument("--backfill",  action="store_true",
                        help="Loop all dates with alerts >= --since and persist outcomes")
    parser.add_argument("--since",     default="2026-01-01",
                        help="Start date for --backfill (YYYY-MM-DD, default: 2026-01-01)")
    args = parser.parse_args()

    if args.backfill:
        _run_backfill(args.symbol, args.since, args.exit_bars)
        return

    alerts = _load_alerts(args.date, args.symbol)
    if not alerts:
        _log(f"No alerts found for {args.symbol} on {args.date}.")
        out_dir = REPO / "artifacts/alert_replay"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"{args.date}.md"
        out_path.write_text(f"No alerts found for {args.symbol} on {args.date}.\n")
        _log(f"Saved: artifacts/alert_replay/{args.date}.md")
        return

    bars = _load_bars_for_replay(args.date, args.symbol)
    results = simulate_replay(alerts, bars, args.exit_bars)
    n_persisted = persist_outcomes(results)
    _log(f"Persisted outcomes for {n_persisted} alert(s) on {args.date}.")
    report  = format_replay_report(results, args.date, args.symbol, args.exit_bars,
                                   total_alerts=len(alerts))

    _log(report)

    out_dir = REPO / "artifacts/alert_replay"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{args.date}.md"
    out_path.write_text(report + "\n")
    _log(f"Saved: artifacts/alert_replay/{args.date}.md")


def _run_backfill(symbol: str, since_str: str, exit_bars: int) -> None:
    """Backfill outcomes for all dates with alerts >= since_str."""
    _log(f"Backfill mode: symbol={symbol} since={since_str} exit_bars={exit_bars}")
    dates = _load_alert_dates(symbol, since_str)
    if not dates:
        _log(f"No alert dates found for {symbol} since {since_str}.")
        return

    _log(f"Found {len(dates)} date(s) with alerts: {dates}")
    total_persisted = 0

    for date_str in dates:
        alerts = _load_alerts(date_str, symbol)
        bars   = _load_bars_for_replay(date_str, symbol)
        results = simulate_replay(alerts, bars, exit_bars)
        n = persist_outcomes(results)
        _log(f"  {date_str}: {len(alerts)} alerts, {len(results)} replayed, {n} outcomes persisted")
        total_persisted += n

    _log(f"Backfill complete. Total outcomes persisted: {total_persisted}")


if __name__ == "__main__":
    main()
