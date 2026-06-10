#!/usr/bin/env python3
"""Plan-zone alert daemon — WF34.

Polls the Schwab API every 60 seconds during market hours, loads today's
AI-generated trade plan from the `trade_plans` database table, and fires a
Telegram TRADE alert when the current TSLA price enters any setup zone.

This is additive alongside setup_detector — it monitors the specific zones
identified by the WF32 AI trade plan, guaranteeing an alert when price reaches
a level the human has already reviewed.

Usage:
    python scripts/plan_monitor.py [--symbol TSLA] [--dry-run]
    Stop: Ctrl-C, or touch config/STOP_TRADING
"""

import json
import os
import sys
import time
from datetime import date, datetime
from pathlib import Path

import requests
from dotenv import load_dotenv

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from adapters.broker.schwab.api_client import SchwabApiClient
from adapters.broker.schwab.oauth_client import OAuthError, SchwabOAuthClient
from core_os.db.engine import SessionLocal
from core_os.safety.kill_switch import is_kill_switch_active
from scripts.backtest_levels import _et_minutes, MARKET_OPEN_MIN_ET, MARKET_CLOSE_MIN_ET

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

REPO = Path(__file__).resolve().parent.parent

PROXIMITY_PCT      = 0.003    # 0.3% buffer around zone edges
POLL_INTERVAL_SEC  = 60

# Emoji per rank
_RANK_EMOJI = {
    "PRIMARY":   "🎯",
    "SECONDARY": "🔶",
    "TERTIARY":  "🔹",
}

# Market open bar filter (naive PST — Mini is always PST)
_MARKET_OPEN_PST_MIN = 6 * 60 + 30   # 6:30 AM PST

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[plan_monitor] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)


# ---------------------------------------------------------------------------
# Zone-check helpers (pure functions — easy to unit test)
# ---------------------------------------------------------------------------


def is_in_zone(price: float, zone_low: float, zone_high: float,
               proximity_pct: float = PROXIMITY_PCT) -> bool:
    """Return True if *price* is within the zone expanded by *proximity_pct*.

    The buffer is computed as ``zone_high * proximity_pct`` so it scales with
    price (same logic used in backtest_levels.py).
    """
    buffer = zone_high * proximity_pct
    return (zone_low - buffer) <= price <= (zone_high + buffer)


def build_alert_key(rank: str, zone_low: float) -> str:
    """Stable deduplication key for one setup slot."""
    return f"{rank}:{zone_low:.2f}"


def should_alert(key: str, alerted_today: set) -> bool:
    """Return True if this setup has not yet been alerted today."""
    return key not in alerted_today


# ---------------------------------------------------------------------------
# DB helpers
# ---------------------------------------------------------------------------


def load_today_plan(symbol: str, today: date):
    """Load the best available trade plan for *symbol* and *today*.

    Prefers ``mode='eod'`` over ``mode='premarket'`` (EOD is more accurate).
    Returns a TradePlan ORM row or None.
    """
    from core_os.db.models import TradePlan  # local import to avoid circular deps

    today_str = today.isoformat()
    try:
        with SessionLocal() as session:
            # Try EOD first, then premarket
            for mode in ("eod", "premarket"):
                row = (
                    session.query(TradePlan)
                    .filter(
                        TradePlan.symbol == symbol,
                        TradePlan.date == today_str,
                        TradePlan.mode == mode,
                    )
                    .first()
                )
                if row is not None:
                    return row
        return None
    except Exception as exc:
        _log(f"WARNING: could not query trade_plans: {exc}", error=True)
        return None


def parse_setups(setups_json: str) -> list:
    """Parse setups_json string into a list of valid setup dicts.

    Filters for setups with a LONG or SHORT direction and non-null zone bounds.
    Preserves original rank order (PRIMARY first).
    """
    try:
        raw = json.loads(setups_json)
    except (json.JSONDecodeError, TypeError) as exc:
        _log(f"WARNING: could not parse setups_json: {exc}", error=True)
        return []

    valid = []
    for s in raw:
        direction = s.get("direction", "")
        zone_low  = s.get("zone_low")
        zone_high = s.get("zone_high")
        if direction in ("LONG", "SHORT") and zone_low is not None and zone_high is not None:
            valid.append(s)
    return valid


# ---------------------------------------------------------------------------
# Alert formatting
# ---------------------------------------------------------------------------


def format_zone_alert(setup: dict, current_price: float) -> str:
    """Build a Telegram-ready alert string for a plan zone touch."""
    rank      = setup.get("rank", "PRIMARY")
    direction = setup.get("direction", "LONG")
    zone_low  = setup.get("zone_low", 0.0)
    zone_high = setup.get("zone_high", 0.0)
    stop      = setup.get("stop")
    target_1  = setup.get("target_1")
    target_2  = setup.get("target_2")
    entry_type = setup.get("entry_type", "")

    emoji = _RANK_EMOJI.get(rank, "🔹")
    from zoneinfo import ZoneInfo
    now_str = datetime.now(ZoneInfo("America/Los_Angeles")).strftime("%Y-%m-%d %H:%M %Z")

    stop_line = f"Stop: ${stop:.2f}" if stop is not None else "Stop: n/a"
    t1 = f"${target_1:.2f}" if target_1 is not None else "n/a"
    t2 = f"${target_2:.2f}" if target_2 is not None else "n/a"
    entry_str = f" {entry_type}" if entry_type else ""

    return (
        f"{emoji} PLAN ZONE ALERT — {rank}\n"
        f"{direction}{entry_str} @ ${zone_low:.2f}–${zone_high:.2f}\n"
        f"Current: ${current_price:.2f}\n"
        f"{stop_line}\n"
        f"T1: {t1} | T2: {t2}\n"
        f"{now_str}"
    )


# ---------------------------------------------------------------------------
# Telegram
# ---------------------------------------------------------------------------


def _send_telegram(text: str, bot_token: str, chat_id: str) -> None:
    if len(text) > 4000:
        text = text[:4000] + "\n\n[truncated]"
    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{bot_token}/sendMessage",
            json={"chat_id": chat_id, "text": text},
            timeout=10,
        )
        if not resp.ok:
            _log(f"Telegram error {resp.status_code}", error=True)
    except Exception as exc:
        _log(f"Telegram send failed: {exc}", error=True)


# ---------------------------------------------------------------------------
# Bar fetching (reuse setup_detector pattern)
# ---------------------------------------------------------------------------

_oauth_alert_sent = False


def fetch_latest_bars(api, symbol: str, target_date: date,
                      bot_token: str = "", chat_id: str = "") -> list:
    """Fetch today's 1-min bars from the Schwab API. Returns [] on any error."""
    global _oauth_alert_sent
    try:
        data = api.get_price_history(
            symbol=symbol,
            start_date=target_date,
            end_date=target_date,
            frequency_type="minute",
            frequency=1,
        )
        candles = data.get("candles", [])
        bars = []
        for c in candles:
            ts = datetime.fromtimestamp(c["datetime"] / 1000)
            pst_minutes = ts.hour * 60 + ts.minute
            if pst_minutes >= _MARKET_OPEN_PST_MIN:
                bars.append({
                    "open":   c["open"],
                    "high":   c["high"],
                    "low":    c["low"],
                    "close":  c["close"],
                    "volume": c["volume"],
                    "ts":     ts,
                })
        return bars
    except OAuthError as exc:
        _log(f"OAuth error: {exc}", error=True)
        if not _oauth_alert_sent:
            _oauth_alert_sent = True
            msg = (
                f"\U0001f534 Schwab OAuth Error (plan_monitor)\n"
                f"{exc}\n\n"
                f"Run: python scripts/schwab_auth.py"
            )
            if bot_token and chat_id:
                _send_telegram(msg, bot_token, chat_id)
        return []
    except Exception as exc:
        _log(f"Bar fetch error: {exc}", error=True)
        return []


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------


def _is_market_hours_et() -> bool:
    """Return True if current time is within regular session (ET timezone-aware)."""
    from zoneinfo import ZoneInfo
    now_et = datetime.now(ZoneInfo("America/New_York"))
    if now_et.weekday() >= 5:
        return False
    mins = now_et.hour * 60 + now_et.minute
    return MARKET_OPEN_MIN_ET <= mins < MARKET_CLOSE_MIN_ET


def main() -> None:  # pragma: no cover
    import argparse

    parser = argparse.ArgumentParser(description="Plan-zone alert daemon (WF34)")
    parser.add_argument("--symbol", default=None,
                        help="Override TRADING_SYMBOL env var")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print alerts to stdout instead of sending Telegram")
    args = parser.parse_args()

    load_dotenv(REPO / ".env")

    # --- Kill switch check (invariant #6) ---
    if is_kill_switch_active():
        _log("KILL SWITCH ACTIVE — aborting.", error=True)
        sys.exit(1)

    symbol = args.symbol or os.getenv("TRADING_SYMBOL", "TSLA")
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat_id   = os.getenv("TELEGRAM_CHAT_ID", "")

    oauth = SchwabOAuthClient.from_env()
    api   = SchwabApiClient(oauth)

    _log(f"Starting plan_monitor | symbol={symbol} | dry_run={args.dry_run}")
    _log("Market hours 06:30–13:00 PST | polling every 60s")

    today: date | None = None
    setups: list = []
    _alerted_today: set = set()

    while _is_market_hours_et():
        # --- Kill switch re-check each cycle ---
        if is_kill_switch_active():
            _log("Kill switch activated — stopping.")
            break

        now_date = date.today()

        # --- Reload plan once per day (or on first run) ---
        if now_date != today:
            today = now_date
            _alerted_today = set()
            plan_row = load_today_plan(symbol, today)
            if plan_row is None:
                _log(f"no trade plan for {today} — skipping alerts (will retry)")
                setups = []
            else:
                setups = parse_setups(plan_row.setups_json)
                _log(f"loaded {len(setups)} setup(s) for {today} (mode={plan_row.mode})")

        # --- Fetch latest bar ---
        bars = fetch_latest_bars(api, symbol, today or date.today(),
                                 bot_token=bot_token, chat_id=chat_id)
        if not bars:
            _log("no bars — skipping poll")
            time.sleep(POLL_INTERVAL_SEC)
            continue

        current_price = bars[-1]["close"]

        # --- Check each setup zone ---
        touched_any = False
        for setup in setups:
            zone_low  = float(setup["zone_low"])
            zone_high = float(setup["zone_high"])
            rank      = setup.get("rank", "PRIMARY")

            if is_in_zone(current_price, zone_low, zone_high):
                key = build_alert_key(rank, zone_low)
                if should_alert(key, _alerted_today):
                    _alerted_today.add(key)
                    message = format_zone_alert(setup, current_price)
                    _log(f"ZONE TOUCH — {rank} zone ${zone_low:.2f}–${zone_high:.2f} "
                         f"price=${current_price:.2f}")
                    if args.dry_run:
                        print(message)
                        print("---")
                    elif bot_token and chat_id:
                        _send_telegram(message, bot_token, chat_id)
                    else:
                        _log("No Telegram creds — dry output:")
                        print(message)
                    touched_any = True
                else:
                    _log(f"zone touch suppressed (already alerted) — {key}")
                    touched_any = True

        if not touched_any:
            _log(f"price=${current_price:.2f} — no zone touch")

        time.sleep(POLL_INTERVAL_SEC)

    _log("market close — exiting")
    sys.exit(0)


if __name__ == "__main__":
    main()
