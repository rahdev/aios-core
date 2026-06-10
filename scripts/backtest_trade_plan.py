#!/usr/bin/env python3
"""Plan-based backtest — WF33.

Uses the `trade_plans` table + `bars` table. Only processes dates where a
Claude-generated trade plan exists. Uses plan setup zones (zone_low/zone_high)
and directions — more accurate than the levels-only simulation.

Priority order: PRIMARY → SECONDARY → TERTIARY. One trade per day.

Filter: setups where |target_1 - entry| >= --min-room (default 10 pts).

Usage:
    python scripts/backtest_trade_plan.py \\
      --symbol TSLA \\
      --start 2026-05-15 \\
      --end 2026-05-18 \\
      --shares 100 \\
      --target 10.0 \\
      --stop 2.5 \\
      --proximity-pct 0.003 \\
      --min-room 10.0

Output saved to artifacts/backtest/trade_plan_YYYYMMDD_HHMMSS.txt.
"""

import argparse
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[backtest_trade_plan] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)


_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from core_os.db.engine import SessionLocal
from core_os.db.models import Bar, TradePlan
# Import shared simulation helpers from backtest_levels
from scripts.backtest_levels import (
    compute_stats,
    find_zone_touch,
    format_report as _format_report_levels,
    save_report,
    simulate_trade,
)

REPO = Path(__file__).resolve().parent.parent
ARTIFACT_DIR = REPO / "artifacts" / "backtest"

_RANK_ORDER = ["PRIMARY", "SECONDARY", "TERTIARY"]


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------

def load_trade_plan(date_str: str, symbol: str) -> dict | None:
    """Return the most recent trade plan for *date_str* and *symbol*, or None."""
    try:
        with SessionLocal() as session:
            row = (
                session.query(TradePlan)
                .filter(TradePlan.date == date_str, TradePlan.symbol == symbol)
                .order_by(TradePlan.created_at.desc())
                .first()
            )
            if row is None:
                return None
            return {
                "date":                date_str,
                "symbol":              row.symbol,
                "mode":                row.mode,
                "market_state":        row.market_state,
                "setups":              json.loads(row.setups_json),
                "no_trade_zone_low":   row.no_trade_zone_low,
                "no_trade_zone_high":  row.no_trade_zone_high,
            }
    except Exception as exc:
        _log(f"WARNING: could not load trade plan for {date_str}: {exc}", error=True)
        return None


def load_bars(date_str: str, symbol: str) -> list[dict]:
    """Return regular-session 1-min bars for *date_str* and *symbol*.

    Filters to 6:30 AM – 1:00 PM PST only (same DST-aware logic as backtest_levels).
    """
    from backtest_levels import _et_minutes, MARKET_OPEN_MIN_ET, MARKET_CLOSE_MIN_ET
    try:
        with SessionLocal() as session:
            rows = (
                session.query(Bar)
                .filter(Bar.symbol == symbol, Bar.date == date_str)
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
                if MARKET_OPEN_MIN_ET <= _et_minutes(r.timestamp) < MARKET_CLOSE_MIN_ET
            ]
    except Exception as exc:
        _log(f"WARNING: could not load bars for {date_str}: {exc}", error=True)
        return []


# ---------------------------------------------------------------------------
# Setup filtering and simulation
# ---------------------------------------------------------------------------

def filter_setups(setups: list[dict], min_room: float) -> list[dict]:
    """Return setups with enough room from entry to target_1.

    Entry is zone_high (LONG) or zone_low (SHORT).
    Filters setups where |target_1 - entry| >= min_room.
    Preserves RANK order.
    """
    out = []
    for s in setups:
        direction = s.get("direction", "")
        zone_high = s.get("zone_high", 0.0)
        zone_low = s.get("zone_low", 0.0)
        target_1 = s.get("target_1", 0.0)

        if direction == "LONG":
            entry = zone_high
            room = target_1 - entry
        elif direction == "SHORT":
            entry = zone_low
            room = entry - target_1
        else:
            _log(f"WARNING: skipping setup with unknown direction {direction!r}", error=True)
            continue

        if room >= min_room:
            out.append(s)
    return out


def run_backtest_day(
    date_str: str,
    plan: dict | None,
    bars: list[dict],
    *,
    shares: int,
    target_pts: float,
    stop_pts: float,
    proximity_pct: float,
    min_room: float,
) -> dict:
    """Simulate one trading day against a trade plan. Returns a result dict."""
    if plan is None:
        return _no_trade(date_str, "no trade plan for date")
    if not bars:
        today = date.today().isoformat()
        note = "session in progress — run after 1:00 PM PT" if date_str >= today else "no bars for date"
        return _no_trade(date_str, note)

    # Sort by rank priority
    setups = sorted(
        plan.get("setups", []),
        key=lambda s: _RANK_ORDER.index(s.get("rank", "TERTIARY"))
        if s.get("rank") in _RANK_ORDER
        else 99,
    )
    qualifying = filter_setups(setups, min_room)

    if not qualifying:
        return _no_trade(date_str, "no setups pass min-room filter")

    for setup in qualifying:
        direction = setup.get("direction", "LONG")
        zone = {
            "zone_low":  setup.get("zone_low",  0.0),
            "zone_high": setup.get("zone_high", 0.0),
        }

        touch_idx = find_zone_touch(zone, bars, direction, proximity_pct)
        if touch_idx is None:
            continue

        entry_price = zone["zone_high"] if direction == "LONG" else zone["zone_low"]
        bars_after = bars[touch_idx + 1:]

        outcome, pnl, exit_price = simulate_trade(
            entry_price, direction, target_pts, stop_pts, shares, bars_after
        )

        rank_label = setup.get("rank", "?")
        level_type = setup.get("level_type", "?")

        return {
            "date":        date_str,
            "outcome":     outcome,
            "direction":   direction,
            "level_type":  f"{rank_label} @ {level_type}",
            "entry_price": entry_price,
            "exit_price":  exit_price,
            "pnl":         pnl,
            "notes":       f"entry={entry_price:.2f} exit={exit_price:.2f}",
        }

    return _no_trade(date_str, "no qualifying setup touched price zone")


def _no_trade(date_str: str, reason: str) -> dict:
    return {
        "date":        date_str,
        "outcome":     "NO_TRADE",
        "direction":   None,
        "level_type":  None,
        "entry_price": None,
        "exit_price":  None,
        "pnl":         0.0,
        "notes":       reason,
    }


# ---------------------------------------------------------------------------
# Report formatting
# ---------------------------------------------------------------------------

def format_report(
    results: list[dict],
    stats: dict,
    symbol: str,
    start: str,
    end: str,
) -> str:
    """Return a human-readable report string."""
    lines = [
        f"Backtest: {symbol}  {start} → {end}  (trade-plan-based)",
        "",
        f"{'Date':<12} {'Outcome':<10} {'Setup':<30} {'P&L':>8}  Notes",
        "-" * 80,
    ]

    for r in results:
        setup_label = r["level_type"] if r["level_type"] else "—"
        pnl_str = f"${r['pnl']:+,.0f}" if r["outcome"] != "NO_TRADE" else "—"
        lines.append(
            f"{r['date']:<12} {r['outcome']:<10} {setup_label:<30} {pnl_str:>8}  {r['notes']}"
        )

    lines += [
        "",
        "-" * 80,
        f"Total P&L:            ${stats['total_pnl']:+,.0f}",
        f"Wins: {stats['win_count']}  "
        f"Losses: {stats['loss_count']}  "
        f"No trade: {stats['no_trade_count']}  "
        f"Win rate: {stats['win_rate']:.0%}",
        f"Expectancy:           ${stats['expectancy']:+,.0f}/trade",
        f"Max drawdown:         ${stats['max_drawdown']:,.0f}",
        f"Max day loss:         ${stats['max_day_loss']:+,.0f}",
        f"Max consecutive losses: {stats['max_consecutive_losses']}",
    ]
    return "\n".join(lines)


def save_plan_report(text: str, run_ts: datetime) -> Path:
    """Write report to artifacts/backtest/ with timestamped filename."""
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"trade_plan_{run_ts.strftime('%Y%m%d_%H%M%S')}.txt"
    out_path = ARTIFACT_DIR / filename
    out_path.write_text(text, encoding="utf-8")
    return out_path


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

def _parse_date(date_str: str) -> date:
    """Parse YYYY-MM-DD or the shorthand 'today'."""
    if date_str.lower() == "today":
        return date.today()
    return date.fromisoformat(date_str)


def _date_range(start_str: str, end_str: str) -> list[str]:
    """Return all weekday dates (YYYY-MM-DD) from start to end inclusive."""
    start = _parse_date(start_str)
    end = _parse_date(end_str)
    dates = []
    current = start
    while current <= end:
        if current.weekday() < 5:  # Mon–Fri
            dates.append(current.isoformat())
        current += timedelta(days=1)
    return dates


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Trade-plan-based backtest (WF33)")
    parser.add_argument("--symbol",        default="TSLA")
    parser.add_argument("--start",         required=True, help="YYYY-MM-DD")
    parser.add_argument("--end",           default=date.today().isoformat(), help="YYYY-MM-DD")
    parser.add_argument("--shares",        type=int,   default=100)
    parser.add_argument("--target",        type=float, default=10.0,  help="profit target in points")
    parser.add_argument("--stop",          type=float, default=2.5,   help="stop loss in points")
    parser.add_argument("--proximity-pct", type=float, default=0.003, help="zone buffer %%")
    parser.add_argument("--min-room",      type=float, default=10.0,  help="min pts from entry to target_1")
    args = parser.parse_args(argv)

    run_ts = datetime.now()
    dates = _date_range(args.start, args.end)
    _log(f"Backtesting {args.symbol} from {args.start} to {args.end} ({len(dates)} trading days)")

    results: list[dict] = []
    for date_str in dates:
        plan = load_trade_plan(date_str, args.symbol)
        bars = load_bars(date_str, args.symbol)
        result = run_backtest_day(
            date_str, plan, bars,
            shares=args.shares,
            target_pts=args.target,
            stop_pts=args.stop,
            proximity_pct=args.proximity_pct,
            min_room=args.min_room,
        )
        results.append(result)
        _log(f"  {date_str}: {result['outcome']}  P&L={result['pnl']:+.0f}")

    stats = compute_stats(results)
    report = format_report(results, stats, args.symbol, args.start, args.end)

    print("\n" + report)

    out_path = save_plan_report(report, run_ts)
    _log(f"Report saved → {out_path}")


if __name__ == "__main__":
    main()
