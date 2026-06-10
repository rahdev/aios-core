#!/usr/bin/env python3
"""Levels-based backtest — WF33.

Simulates trading at detected price zones (from the `levels` table) against
1-min bar data. One trade per day (first qualifying zone touched).

Direction logic:
  - room_up = distance from zone_high to next level above
  - room_down = distance from zone_low to next level below
  - room_up >= room_down → LONG (buy zone, target upside)
  - room_down >  room_up → SHORT (sell zone, target downside)
  - Neither >= --min-room → skip zone

Usage:
    python scripts/backtest_levels.py \\
      --symbol TSLA \\
      --start 2026-05-01 \\
      --end 2026-05-18 \\
      --shares 100 \\
      --target 10.0 \\
      --stop 2.5 \\
      --proximity-pct 0.003 \\
      --min-room 10.0

Output saved to artifacts/backtest/levels_YYYYMMDD_HHMMSS.txt.
"""

import argparse
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

_ET = ZoneInfo("America/New_York")
_UTC8_OFFSET = timedelta(hours=8)
MARKET_OPEN_MIN_ET  = 9 * 60 + 30   # 6:30 AM PST
MARKET_CLOSE_MIN_ET = 16 * 60        # 1:00 PM PST


def _et_minutes(ts: datetime) -> int:
    """Convert naive UTC-8 stored timestamp to ET minute-of-day."""
    utc_ts = (ts + _UTC8_OFFSET).replace(tzinfo=ZoneInfo("UTC"))
    et_ts = utc_ts.astimezone(_ET)
    return et_ts.hour * 60 + et_ts.minute


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[backtest_levels] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)


_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from core_os.db.engine import SessionLocal
from core_os.db.models import Bar, Level

REPO = Path(__file__).resolve().parent.parent
ARTIFACT_DIR = REPO / "artifacts" / "backtest"


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------

def load_levels(date_str: str, symbol: str) -> list[dict]:
    """Return tradeable levels for *date_str* and *symbol*, highest-significance first."""
    try:
        with SessionLocal() as session:
            rows = (
                session.query(Level)
                .filter(
                    Level.date == date_str,
                    Level.symbol == symbol,
                    Level.is_tradeable.is_(True),
                )
                .order_by(Level.significance_score.desc())
                .all()
            )
            return [
                {
                    "level_type":         r.level_type,
                    "zone_low":           r.zone_low,
                    "zone_high":          r.zone_high,
                    "significance_score": r.significance_score,
                    "price_centroid":     r.price_centroid,
                }
                for r in rows
            ]
    except Exception as exc:
        _log(f"WARNING: could not load levels for {date_str}: {exc}", error=True)
        return []


def load_bars(date_str: str, symbol: str) -> list[dict]:
    """Return regular-session 1-min bars for *date_str* and *symbol*.

    Filters to 9:30 AM – 1:00 PM PST only (same DST-aware logic as compute_levels).
    Bars are stored as naive UTC-8; converted to ET before filtering.
    """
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
# Core simulation helpers (pure functions — testable without DB)
# ---------------------------------------------------------------------------

def pick_direction(
    zone: dict,
    all_levels: list[dict],
    min_room: float,
    day_high: float | None = None,
    day_low: float | None = None,
) -> tuple[str | None, float, float]:
    """Determine trade direction for *zone* based on room to adjacent levels.

    When no level exists above/below, falls back to actual intraday bar range
    (day_high/day_low) as the cap — prevents the 999-default from overriding
    real room calculations and picking the wrong direction.

    Parameters
    ----------
    zone:       The candidate zone dict (must have zone_low, zone_high).
    all_levels: All tradeable levels for the day (including *zone* itself).
    min_room:   Minimum points of clear space required in the chosen direction.
    day_high:   Session high from bars (used when no level exists above zone).
    day_low:    Session low from bars (used when no level exists below zone).

    Returns
    -------
    (direction, room_up, room_down)
    direction is 'LONG', 'SHORT', or None (skip — insufficient room).
    """
    zone_low = zone["zone_low"]
    zone_high = zone["zone_high"]

    levels_above = [l for l in all_levels if l["zone_low"] > zone_high]
    levels_below = [l for l in all_levels if l["zone_high"] < zone_low]

    # Room to nearest structural level; fall back to actual bar range if none
    if levels_above:
        room_up = min(l["zone_low"] - zone_high for l in levels_above)
    elif day_high is not None:
        room_up = max(0.0, day_high - zone_high)
    else:
        room_up = 0.0

    if levels_below:
        room_down = min(zone_low - l["zone_high"] for l in levels_below)
    elif day_low is not None:
        room_down = max(0.0, zone_low - day_low)
    else:
        room_down = 0.0

    if room_up >= room_down and room_up >= min_room:
        return "LONG", room_up, room_down
    if room_down > room_up and room_down >= min_room:
        return "SHORT", room_up, room_down
    return None, room_up, room_down


def find_zone_touch(
    zone: dict,
    bars: list[dict],
    direction: str,
    proximity_pct: float,
) -> int | None:
    """Return the index of the first bar where price enters *zone*, or None.

    For LONG: price dips into the zone (bar.low <= expanded_zone_high).
    For SHORT: price pushes into the zone (bar.high >= expanded_zone_low).
    Zone is expanded by *proximity_pct* on each side.
    """
    zone_low = zone["zone_low"]
    zone_high = zone["zone_high"]

    ext_low = zone_low * (1.0 - proximity_pct)
    ext_high = zone_high * (1.0 + proximity_pct)

    for i, bar in enumerate(bars):
        # Bar must overlap with the expanded zone
        if bar["high"] < ext_low or bar["low"] > ext_high:
            continue
        if direction == "LONG" and bar["low"] <= ext_high:
            return i
        if direction == "SHORT" and bar["high"] >= ext_low:
            return i
    return None


def simulate_trade(
    entry_price: float,
    direction: str,
    target_pts: float,
    stop_pts: float,
    shares: int,
    bars_after_entry: list[dict],
) -> tuple[str, float, float]:
    """Simulate a trade and return (outcome, pnl_dollars, exit_price).

    Checks bars in order; first target/stop hit wins.
    If session ends without hitting either, exits at the last bar's close.

    outcome: 'WIN' | 'LOSS'
    """
    if direction == "LONG":
        target = entry_price + target_pts
        stop = entry_price - stop_pts
    else:  # SHORT
        target = entry_price - target_pts
        stop = entry_price + stop_pts

    for bar in bars_after_entry:
        if direction == "LONG":
            if bar["high"] >= target:
                return "WIN", target_pts * shares, target
            if bar["low"] <= stop:
                return "LOSS", -stop_pts * shares, stop
        else:
            if bar["low"] <= target:
                return "WIN", target_pts * shares, target
            if bar["high"] >= stop:
                return "LOSS", -stop_pts * shares, stop

    # End of session — exit at last bar's close
    if bars_after_entry:
        exit_price = bars_after_entry[-1]["close"]
        if direction == "LONG":
            pnl = (exit_price - entry_price) * shares
        else:
            pnl = (entry_price - exit_price) * shares
        outcome = "WIN" if pnl > 0 else "LOSS"
        return outcome, round(pnl, 2), exit_price

    return "LOSS", 0.0, entry_price


# ---------------------------------------------------------------------------
# Day simulation
# ---------------------------------------------------------------------------

def run_backtest_day(
    date_str: str,
    levels: list[dict],
    bars: list[dict],
    *,
    shares: int,
    target_pts: float,
    stop_pts: float,
    proximity_pct: float,
    min_room: float,
) -> dict:
    """Simulate one trading day. Returns a result dict."""
    if not levels:
        return _no_trade(date_str, "no levels for date")
    if not bars:
        today = date.today().isoformat()
        note = "session in progress — run after 1:00 PM PT" if date_str >= today else "no bars for date"
        return _no_trade(date_str, note)

    day_high = max(b["high"] for b in bars) if bars else None
    day_low  = min(b["low"]  for b in bars) if bars else None

    for zone in levels:
        direction, room_up, room_down = pick_direction(
            zone, levels, min_room, day_high=day_high, day_low=day_low
        )
        if direction is None:
            continue

        touch_idx = find_zone_touch(zone, bars, direction, proximity_pct)
        if touch_idx is None:
            continue

        entry_price = zone["zone_high"] if direction == "LONG" else zone["zone_low"]
        bars_after = bars[touch_idx + 1:]

        outcome, pnl, exit_price = simulate_trade(
            entry_price, direction, target_pts, stop_pts, shares, bars_after
        )

        return {
            "date":        date_str,
            "outcome":     outcome,
            "direction":   direction,
            "level_type":  zone["level_type"],
            "entry_price": entry_price,
            "exit_price":  exit_price,
            "pnl":         pnl,
            "notes":       f"up={room_up:.1f} dn={room_down:.1f}",
        }

    return _no_trade(date_str, "no qualifying zones touched")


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
# Stats
# ---------------------------------------------------------------------------

def compute_stats(results: list[dict]) -> dict:
    """Compute summary statistics from a list of day result dicts."""
    trades = [r for r in results if r["outcome"] in ("WIN", "LOSS")]
    wins = [r for r in trades if r["outcome"] == "WIN"]
    losses = [r for r in trades if r["outcome"] == "LOSS"]
    no_trades = [r for r in results if r["outcome"] == "NO_TRADE"]

    trade_count = len(trades)
    win_count = len(wins)
    loss_count = len(losses)

    total_pnl = sum(r["pnl"] for r in trades)
    win_rate = win_count / trade_count if trade_count > 0 else 0.0
    expectancy = total_pnl / trade_count if trade_count > 0 else 0.0

    # Max drawdown (peak-to-trough on running cumulative P&L)
    cumulative = 0.0
    peak = 0.0
    max_drawdown = 0.0
    for r in results:
        cumulative += r["pnl"]
        if cumulative > peak:
            peak = cumulative
        drawdown = peak - cumulative
        if drawdown > max_drawdown:
            max_drawdown = drawdown

    # Max consecutive losses
    max_consec = 0
    consec = 0
    for r in results:
        if r["outcome"] == "LOSS":
            consec += 1
            max_consec = max(max_consec, consec)
        elif r["outcome"] == "WIN":
            consec = 0

    max_day_loss = min((r["pnl"] for r in results if r["pnl"] < 0), default=0.0)

    return {
        "total_pnl":               total_pnl,
        "win_count":               win_count,
        "loss_count":              loss_count,
        "no_trade_count":          len(no_trades),
        "trade_count":             trade_count,
        "win_rate":                win_rate,
        "expectancy":              expectancy,
        "max_drawdown":            max_drawdown,
        "max_consecutive_losses":  max_consec,
        "max_day_loss":            max_day_loss,
    }


# ---------------------------------------------------------------------------
# Formatting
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
        f"Backtest: {symbol}  {start} → {end}  (levels-based)",
        "",
        f"{'Date':<12} {'Outcome':<10} {'Direction':<22} {'P&L':>8}  Notes",
        "-" * 70,
    ]

    for r in results:
        direction_label = (
            f"{r['direction']} @ {r['level_type']}" if r["direction"] else "—"
        )
        pnl_str = f"${r['pnl']:+,.0f}" if r["outcome"] != "NO_TRADE" else "—"
        lines.append(
            f"{r['date']:<12} {r['outcome']:<10} {direction_label:<22} {pnl_str:>8}  {r['notes']}"
        )

    lines += [
        "",
        "-" * 70,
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


def save_report(text: str, run_ts: datetime) -> Path:
    """Write the report to artifacts/backtest/ and return the path."""
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"levels_{run_ts.strftime('%Y%m%d_%H%M%S')}.txt"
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
    parser = argparse.ArgumentParser(description="Levels-based backtest (WF33)")
    parser.add_argument("--symbol",             default="TSLA")
    parser.add_argument("--start",              required=True,  help="YYYY-MM-DD")
    parser.add_argument("--end",                default=date.today().isoformat(), help="YYYY-MM-DD")
    parser.add_argument("--shares",             type=int,   default=100)
    parser.add_argument("--target",             type=float, default=10.0,  help="profit target in points")
    parser.add_argument("--stop",               type=float, default=2.5,   help="stop loss in points")
    parser.add_argument("--proximity-pct",      type=float, default=0.003, help="zone buffer %%")
    parser.add_argument("--min-room",           type=float, default=10.0,  help="min points to next level")
    args = parser.parse_args(argv)

    run_ts = datetime.now()
    dates = _date_range(args.start, args.end)
    _log(f"Backtesting {args.symbol} from {args.start} to {args.end} ({len(dates)} trading days)")

    results: list[dict] = []
    for date_str in dates:
        levels = load_levels(date_str, args.symbol)
        bars = load_bars(date_str, args.symbol)
        result = run_backtest_day(
            date_str, levels, bars,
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

    out_path = save_report(report, run_ts)
    _log(f"Report saved → {out_path}")


if __name__ == "__main__":
    main()
