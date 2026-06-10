#!/usr/bin/env python3
"""Real-time setup alerting daemon for TSLA (or any symbol).

Runs during market hours (6:25–13:05 PST), polls 1-min bars every 60s,
detects trade setup formation, and sends Telegram push with checklist +
TRADE / NO-TRADE recommendation.

Usage:
    python scripts/setup_detector.py [--symbol TSLA]
    python scripts/setup_detector.py [--symbol TSLA] --dry-run
    Stop: Ctrl-C, or touch config/STOP_TRADING
"""

import argparse
import json
import os
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import requests
from dotenv import load_dotenv

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from adapters.broker.schwab.api_client import SchwabApiClient
from adapters.broker.schwab.oauth_client import OAuthError, SchwabOAuthClient
from core_os.db.engine import SessionLocal, engine
from core_os.db.models import Alert, Base
from core_os.safety.kill_switch import is_kill_switch_active
from scripts.compute_edge_table import lookup_edge
from sqlalchemy import text

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

REPO = Path(__file__).resolve().parent.parent
EDGE_TABLE_PATH = REPO / "artifacts/edge_table/edge_table.json"
PATTERN_EDGE_PATH = REPO / "artifacts/edge_table/pattern_edge.json"

# Market hours — naive PST minutes since midnight
MARKET_OPEN_MIN  = 6 * 60 + 25   # 385 — 6:25 PST
MARKET_CLOSE_MIN = 13 * 60 + 5   # 785 — 13:05 PST

# Detection thresholds — mirror tag_engine values
VWAP_TOL_PCT        = 0.0015   # 0.15% — matches tag_engine _location_tag vwap threshold
BREAKOUT_THRESH_PCT = 0.001    # 0.1% above prior session high to avoid false triggers
EXTENDED_BARS       = 3        # consecutive bars on one side of VWAP before reclaim fires
COOLDOWN_BARS       = 10       # bars before same setup can re-alert
RESET_DISTANCE_PCT  = 0.005    # 0.5% — price must move this far away to reset cooldown

POLL_INTERVAL_SEC   = 60

# Gate 2 — minimum significance score for a level to count as "at a level"
GATE2_MIN_SIGNIFICANCE = 2.0


# ---------------------------------------------------------------------------
# Logging helper
# ---------------------------------------------------------------------------

def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[setup_detector] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)

# Module-level: alert once per daemon lifetime, not every failed poll
_oauth_alert_sent = False


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------

@dataclass
class DetectedSetup:
    pattern_type: str      # "vwap_acceptance"|"vwap_rejection"|"range_breakout"|"vwap_reclaim"
    direction: str         # "LONG"|"SHORT"
    reference_level: float  # VWAP value, or session high/low that triggered
    current_price: float    # close of the triggering bar
    trigger_bar_ts: datetime  # naive PST — when setup was confirmed
    location_tag: str      # for edge lookup: "vwap"|"range_high"|"range_low"
    acceptance_type: str   # for edge lookup: "acceptance"|"rejection"|"unclear"
    setup_tag: str         # for edge lookup: e.g. "vwap_reclaim"|"momentum"
    market_state: str      # for edge lookup: computed from last 10 bars
    auction_state: str     # for edge lookup: "opening"|"mid_day"|"closing"


@dataclass
class AlertRecord:
    dedup_key: tuple
    bar_index_at_alert: int
    reference_level: float


# ---------------------------------------------------------------------------
# VWAP calculation
# ---------------------------------------------------------------------------

def compute_session_vwap(bars: list) -> float | None:
    """Cumulative VWAP from first bar through last bar in list."""
    total_pv = 0.0
    total_vol = 0.0
    for b in bars:
        typical = (b["high"] + b["low"] + b["close"]) / 3.0
        total_pv += typical * float(b["volume"])
        total_vol += float(b["volume"])
    if total_vol == 0:
        return None
    return total_pv / total_vol


# ---------------------------------------------------------------------------
# Market state helpers (ported from tag_engine)
# ---------------------------------------------------------------------------

def _has_consecutive_streak(values: list, direction: str, min_len: int) -> bool:
    """Check if there are min_len consecutive values moving in direction."""
    streak = 1
    for i in range(1, len(values)):
        if direction == "shrinking" and values[i] < values[i - 1]:
            streak += 1
        elif direction == "growing" and values[i] > values[i - 1]:
            streak += 1
        else:
            streak = 1
        if streak >= min_len:
            return True
    return False


def _count_directional_bars(bars: list) -> int:
    """Count bars that are directional (higher H+L or lower H+L vs prior bar)."""
    if len(bars) < 2:
        return 0
    count = 0
    for i in range(1, len(bars)):
        prev, curr = bars[i - 1], bars[i]
        if curr["high"] > prev["high"] and curr["low"] > prev["low"]:
            count += 1
        elif curr["high"] < prev["high"] and curr["low"] < prev["low"]:
            count += 1
    return count


def _compute_market_state_live(bars: list) -> str:
    """Classify market structure using last 10 bars. Ported from tag_engine._market_state."""
    window = bars[-10:]
    n = len(window)

    if n < 3:
        return "unclear"

    all_highs = [c["high"] for c in window]
    all_lows  = [c["low"]  for c in window]
    total_range = max(all_highs) - min(all_lows)
    midpoint = (max(all_highs) + min(all_lows)) / 2.0
    if midpoint > 0 and total_range / midpoint < 0.003:
        return "balance"

    ranges = [c["high"] - c["low"] for c in window]
    if _has_consecutive_streak(ranges, direction="shrinking", min_len=3):
        return "compression"

    if _has_consecutive_streak(ranges, direction="growing", min_len=3):
        return "expansion"

    threshold = max(7, int(n * 0.7 + 0.5)) if n >= 10 else max(1, round(n * 0.7))
    directional = _count_directional_bars(window)
    if directional >= threshold:
        return "trend"

    return "unclear"


def _compute_auction_state_live(ts: datetime) -> str:
    """Classify trade entry time into session window. Ported from tag_engine._auction_state."""
    h, m = ts.hour, ts.minute
    total_minutes = h * 60 + m
    # 06:30 = 390, 07:00 = 420, 12:30 = 750, 13:00 = 780
    if 390 <= total_minutes < 420:
        return "opening"
    if 420 <= total_minutes < 750:
        return "mid_day"
    if 750 <= total_minutes < 780:
        return "closing"
    return ""


# ---------------------------------------------------------------------------
# Setup detectors
# ---------------------------------------------------------------------------

def detect_vwap_setups(bars: list, vwap: float) -> list:
    """Detect VWAP acceptance and VWAP rejection patterns."""
    if len(bars) < 4:
        return []

    setups = []

    for direction in ("LONG", "SHORT"):
        # 1. Find the most recent VWAP cross in the last 8 bars
        window = bars[-8:] if len(bars) >= 8 else bars
        cross_idx = None
        for i in range(1, len(window)):
            if direction == "LONG":
                cross = (
                    window[i - 1]["close"] < vwap
                    and window[i]["close"] >= vwap * (1 + VWAP_TOL_PCT)
                )
            else:
                cross = (
                    window[i - 1]["close"] > vwap
                    and window[i]["close"] <= vwap * (1 - VWAP_TOL_PCT)
                )
            if cross:
                cross_idx = i  # keep the MOST recent cross

        if cross_idx is None:
            continue

        # 2. Find test bars (bars i+1 through i+3 after cross)
        test_bars = []
        for j in range(cross_idx + 1, min(cross_idx + 4, len(window))):
            b = window[j]
            if b["low"] <= vwap * (1 + VWAP_TOL_PCT) and b["high"] >= vwap * (1 - VWAP_TOL_PCT):
                test_bars.append((j, b))

        if not test_bars:
            continue

        # 3. Classify acceptance vs rejection
        acceptance_type = None

        if len(test_bars) >= 2:
            acceptance_type = "acceptance"
        elif len(test_bars) == 1:
            test_bar_idx, test_bar = test_bars[0]
            if direction == "LONG" and test_bar["close"] >= vwap:
                acceptance_type = "acceptance"
            elif direction == "SHORT" and test_bar["close"] <= vwap:
                acceptance_type = "acceptance"
            else:
                # Check if next bar (after the single test bar) closes opposite
                next_idx = test_bar_idx + 1
                if next_idx < len(window):
                    next_bar = window[next_idx]
                    next_tests = (
                        next_bar["low"] <= vwap * (1 + VWAP_TOL_PCT)
                        and next_bar["high"] >= vwap * (1 - VWAP_TOL_PCT)
                    )
                    if not next_tests:
                        if direction == "LONG" and next_bar["close"] < vwap:
                            acceptance_type = "rejection"
                        elif direction == "SHORT" and next_bar["close"] > vwap:
                            acceptance_type = "rejection"

        if acceptance_type is None:
            continue

        # Determine setup_tag: vwap_reclaim if cross came after 3+ bars on one side
        bars_before_cross = window[:cross_idx]
        if direction == "LONG":
            extended_before = sum(1 for b in bars_before_cross[-3:] if b["close"] < vwap)
        else:
            extended_before = sum(1 for b in bars_before_cross[-3:] if b["close"] > vwap)
        setup_tag = "vwap_reclaim" if extended_before >= 3 else "pullback"

        # 4. Alert fires on the confirmation bar (bar after the last test bar)
        last_test_idx = test_bars[-1][0]
        confirm_idx = last_test_idx + 1
        if confirm_idx >= len(window):
            # Use the last test bar itself as the trigger
            trigger_bar = test_bars[-1][1]
        else:
            trigger_bar = window[confirm_idx]

        setups.append(DetectedSetup(
            pattern_type=f"vwap_{acceptance_type}",
            direction=direction,
            reference_level=vwap,
            current_price=trigger_bar["close"],
            trigger_bar_ts=trigger_bar["ts"],
            location_tag="vwap",
            acceptance_type=acceptance_type,
            setup_tag=setup_tag,
            market_state="",
            auction_state="",
        ))

    return setups


def detect_range_breakout(bars: list) -> list:
    """Detect breakout above session high or below session low."""
    if len(bars) < 2:
        return []

    prior_bars = bars[:-1]
    current_bar = bars[-1]

    session_high_prior = max(b["high"] for b in prior_bars)
    session_low_prior  = min(b["low"]  for b in prior_bars)

    setups = []

    # LONG breakout
    if current_bar["close"] > session_high_prior * (1 + BREAKOUT_THRESH_PCT):
        setups.append(DetectedSetup(
            pattern_type="range_breakout",
            direction="LONG",
            reference_level=session_high_prior,
            current_price=current_bar["close"],
            trigger_bar_ts=current_bar["ts"],
            location_tag="range_high",
            acceptance_type="unclear",
            setup_tag="momentum",
            market_state="",
            auction_state="",
        ))

    # SHORT breakout
    if current_bar["close"] < session_low_prior * (1 - BREAKOUT_THRESH_PCT):
        setups.append(DetectedSetup(
            pattern_type="range_breakout",
            direction="SHORT",
            reference_level=session_low_prior,
            current_price=current_bar["close"],
            trigger_bar_ts=current_bar["ts"],
            location_tag="range_low",
            acceptance_type="unclear",
            setup_tag="momentum",
            market_state="",
            auction_state="",
        ))

    return setups


def detect_vwap_reclaim(bars: list, vwap: float) -> list:
    """Detect VWAP reclaim after extended period on one side."""
    if len(bars) < EXTENDED_BARS + 1:
        return []

    extended = bars[-(EXTENDED_BARS + 1):-1]   # last EXTENDED_BARS bars before current
    current  = bars[-1]

    # LONG reclaim: extended bars all below VWAP, current closes above
    if (all(b["close"] < vwap for b in extended)
            and current["close"] >= vwap * (1 + VWAP_TOL_PCT)):
        return [DetectedSetup(
            pattern_type="vwap_reclaim",
            direction="LONG",
            reference_level=vwap,
            current_price=current["close"],
            trigger_bar_ts=current["ts"],
            location_tag="vwap",
            acceptance_type="unclear",
            setup_tag="vwap_reclaim",
            market_state="",
            auction_state="",
        )]

    # SHORT reclaim: extended bars all above VWAP, current closes below
    if (all(b["close"] > vwap for b in extended)
            and current["close"] <= vwap * (1 - VWAP_TOL_PCT)):
        return [DetectedSetup(
            pattern_type="vwap_reclaim",
            direction="SHORT",
            reference_level=vwap,
            current_price=current["close"],
            trigger_bar_ts=current["ts"],
            location_tag="vwap",
            acceptance_type="unclear",
            setup_tag="vwap_reclaim",
            market_state="",
            auction_state="",
        )]

    return []


def detect_failed_breakout(bars: list, recent_alerts: dict, bar_index: int = 0) -> list:
    """Detect failed breakout (trap) patterns.

    Fires when a prior range_breakout alert reverses back through its reference
    level — signaling a breakout trap. Direction is opposite to the original
    breakout (LONG breakout trap → SHORT alert, SHORT breakout trap → LONG alert).

    Only fires for breakouts that occurred within the last COOLDOWN_BARS bars.
    """
    if not bars or not recent_alerts:
        return []

    current_bar = bars[-1]
    setups = []

    for key, record in recent_alerts.items():
        pattern_type, direction, _level_bucket = key
        if pattern_type != "range_breakout":
            continue

        # Only consider breakouts still within the cooldown window
        if (bar_index - record.bar_index_at_alert) >= COOLDOWN_BARS:
            continue

        L = record.reference_level

        if direction == "LONG" and current_bar["close"] < L:
            # LONG breakout reversed below prior high → SHORT trap
            trap_direction = "SHORT"
            location_tag = "range_high"
        elif direction == "SHORT" and current_bar["close"] > L:
            # SHORT breakout reversed above prior low → LONG trap
            trap_direction = "LONG"
            location_tag = "range_low"
        else:
            continue

        setups.append(DetectedSetup(
            pattern_type="failed_breakout",
            direction=trap_direction,
            reference_level=L,
            current_price=current_bar["close"],
            trigger_bar_ts=current_bar["ts"],
            location_tag=location_tag,
            acceptance_type="failed_breakout",
            setup_tag="failed_breakout",
            market_state="",
            auction_state="",
        ))

    return setups


def detect_setups(bars: list, vwap, market_state: str, auction_state: str,
                  recent_alerts: dict | None = None, bar_index: int = 0) -> list:
    """Master detection function. Calls all detectors and attaches context tags."""
    if len(bars) < 4 or vwap is None:
        return []

    setups: list[DetectedSetup] = []
    setups.extend(detect_vwap_setups(bars, vwap))
    setups.extend(detect_range_breakout(bars))
    setups.extend(detect_vwap_reclaim(bars, vwap))
    setups.extend(detect_failed_breakout(bars, recent_alerts or {}, bar_index=bar_index))

    for s in setups:
        s.market_state = market_state
        s.auction_state = auction_state

    return setups


# ---------------------------------------------------------------------------
# Deduplication
# ---------------------------------------------------------------------------

def _make_dedup_key(setup: DetectedSetup) -> tuple:
    level_bucket = round(setup.reference_level * 4) / 4   # nearest $0.25
    return (setup.pattern_type, setup.direction, level_bucket)


def is_duplicate(setup: DetectedSetup, recent_alerts: dict, bar_index: int, current_price: float) -> bool:
    key = _make_dedup_key(setup)
    if key not in recent_alerts:
        return False
    record = recent_alerts[key]
    # Reset cooldown if price moved far from the level
    dist = abs(current_price - record.reference_level) / record.reference_level
    if dist > RESET_DISTANCE_PCT:
        del recent_alerts[key]
        return False
    return (bar_index - record.bar_index_at_alert) < COOLDOWN_BARS


# ---------------------------------------------------------------------------
# Edge lookup helpers
# ---------------------------------------------------------------------------

def _build_query_tags(setup: DetectedSetup) -> dict:
    """Build the tag dict passed to lookup_edge()."""
    tags = {}
    if setup.location_tag:
        tags["location_tag"] = setup.location_tag
    if setup.acceptance_type and setup.acceptance_type != "unclear":
        tags["acceptance_type"] = setup.acceptance_type
    if setup.setup_tag:
        tags["setup_tag"] = setup.setup_tag
    if setup.market_state and setup.market_state != "unclear":
        tags["market_state"] = setup.market_state
    if setup.auction_state:
        tags["auction_state"] = setup.auction_state
    return tags


def make_recommendation(setup: DetectedSetup, edge, pattern_edge: dict | None = None) -> str:
    """Return TRADE | NO-TRADE | UNCERTAIN.

    Gate 1 priority (WF30/WF31 refinement):
    1. Pattern edge (pattern_type + direction key):
       - POSITIVE_EDGE → TRADE
       - NEGATIVE_EDGE → NO-TRADE (hard block — Gate 2 will not override)
       - INSUFFICIENT_DATA → fall through to tag edge (data still building)
       - UNCERTAIN → fall through to tag edge
    2. Tag-based edge table lookup
    3. UNCERTAIN if neither is conclusive

    Gate 2 (level proximity) is applied in the main loop, not here.
    """
    # 1. Check pattern edge first (direct historical performance of this exact pattern)
    if pattern_edge:
        pattern_key = f"{setup.pattern_type}_{setup.direction}"
        pe = pattern_edge.get(pattern_key)
        if pe is not None:
            pe_signal = pe.get("edge_signal", "")
            if pe_signal == "POSITIVE_EDGE":
                return "TRADE"
            if pe_signal == "NEGATIVE_EDGE":
                return "NO-TRADE"
            # INSUFFICIENT_DATA or UNCERTAIN → fall through to tag-based edge

    # 2. Tag-based edge table fallback
    if edge is None:
        return "UNCERTAIN"
    signal = edge.get("edge_signal", "")
    if signal == "POSITIVE_EDGE":
        return "TRADE"
    if signal == "NEGATIVE_EDGE":
        return "NO-TRADE"
    return "UNCERTAIN"


# ---------------------------------------------------------------------------
# Gate 2 — Level proximity check (WF31)
# ---------------------------------------------------------------------------

def is_price_at_level(
    current_price: float,
    symbol: str,
    trade_date: date,
    min_significance: float = GATE2_MIN_SIGNIFICANCE,
) -> bool:
    """Return True if current_price falls within any tradeable level zone.

    Queries EOD levels (mode='eod') for the given symbol and date.
    Returns False if no qualifying levels exist or the DB is unreachable.
    Note: this is fail-closed for TRADE alerts — absence of levels data
    converts TRADE to UNCERTAIN rather than passing the gate.

    Minimum significance threshold: significance_score >= min_significance
    requires at least 2 touches OR a PDH/PDL type bonus.
    """
    try:
        date_str = trade_date.isoformat() if hasattr(trade_date, "isoformat") else str(trade_date)
        with SessionLocal() as session:
            rows = session.execute(
                text(
                    "SELECT zone_low, zone_high, significance_score "
                    "FROM levels "
                    "WHERE symbol = :sym AND date = :dt "
                    "  AND mode = 'eod' "
                    "  AND is_tradeable = 1 "
                    "  AND significance_score >= :min_sig"
                ),
                {"sym": symbol, "dt": date_str, "min_sig": min_significance},
            ).fetchall()

        if not rows:
            # No qualifying levels found — price is not at a level
            return False

        for zone_low, zone_high, _score in rows:
            if float(zone_low) <= current_price <= float(zone_high):
                return True
        return False

    except Exception as e:
        _log(f"WARNING: Gate 2 level query failed: {e} — treating as not at level", error=True)
        return False


def apply_gate2(
    recommendation: str,
    current_price: float,
    symbol: str,
    trade_date: date,
) -> str:
    """Apply Gate 2 (level proximity) to a recommendation.

    Rules:
    - NO-TRADE (NEGATIVE_EDGE hard block from Gate 1) → unchanged
    - Not at a qualifying level → UNCERTAIN
    - At a qualifying level → keep recommendation as-is (TRADE or UNCERTAIN)
    """
    if recommendation == "NO-TRADE":
        # Gate 1 hard block; Gate 2 cannot override
        return recommendation

    at_level = is_price_at_level(current_price, symbol, trade_date)
    if not at_level:
        return "UNCERTAIN"
    return recommendation


# ---------------------------------------------------------------------------
# Alert formatting
# ---------------------------------------------------------------------------

def format_alert(symbol: str, setup: DetectedSetup, edge, recommendation: str) -> str:
    """Format a Telegram-ready alert. Lines ≤ 60 chars."""

    # Pattern label
    pattern_labels = {
        "vwap_acceptance":  "VWAP Acceptance",
        "vwap_rejection":   "VWAP Rejection",
        "range_breakout":   "Range Breakout",
        "vwap_reclaim":     "VWAP Reclaim",
        "failed_breakout":  "Failed Breakout (Trap)",
    }
    pattern_label = pattern_labels.get(setup.pattern_type, setup.pattern_type)

    # Level label
    level_labels = {
        "vwap":       "VWAP",
        "range_high": "Prior high",
        "range_low":  "Prior low",
    }
    level_label = level_labels.get(setup.location_tag, setup.location_tag)

    # Time
    time_str = setup.trigger_bar_ts.strftime("%H:%M")

    # Price pct
    pct = (setup.current_price - setup.reference_level) / setup.reference_level * 100
    pct_str = f"{pct:+.2f}%"

    # Checklist booleans
    location_ok   = True
    structure_ok  = setup.market_state in ("trend", "compression", "expansion")
    accept_ok     = setup.acceptance_type in ("acceptance", "rejection", "failed_breakout")
    volatility_ok = setup.market_state not in ("balance", "unclear", "")

    def chk(ok: bool) -> str:
        return "✓" if ok else "✗"

    # Header + checklist
    header = (
        f"⚡ {symbol} Setup — {time_str} PST\n"
        "\n"
        f"Pattern:  {pattern_label} ({setup.direction})\n"
        f"{level_label}: ${setup.reference_level:.2f}\n"
        f"Current:  ${setup.current_price:.2f} ({pct_str})\n"
        "\n"
        f"Location:  {setup.location_tag:<14} {chk(location_ok)}\n"
        f"Structure: {setup.market_state:<14} {chk(structure_ok)}\n"
        f"Accept:    {setup.acceptance_type:<14} {chk(accept_ok)}\n"
        f"Volatility:{setup.market_state:<14} {chk(volatility_ok)}\n"
    )

    # A7 edge line
    if edge is not None:
        expectancy = edge.get("expectancy", 0.0)
        win_rate   = edge.get("win_rate", 0.0) * 100 if edge.get("win_rate", 0.0) <= 1.0 else edge.get("win_rate", 0.0)
        n          = edge.get("n", 0)
        edge_signal = edge.get("edge_signal", "")
        edge_line = f"\nA7 Edge: E={expectancy:+.2f}  WR={win_rate:.1f}%  n={n}\nSignal: {edge_signal}\n"
    else:
        edge_line = ""

    watch_direction = "above" if setup.direction == "LONG" else "below"

    if recommendation == "TRADE":
        return (
            header
            + edge_line
            + f"\n→ TRADE\n"
            f"Watch: hold {watch_direction} ${setup.reference_level:.2f}"
        )

    elif recommendation == "NO-TRADE":
        # Pick first failing criterion for reason
        if not structure_ok:
            reason = "balance structure, no clear direction"
        elif not accept_ok:
            reason = "no acceptance/rejection confirmation"
        elif not volatility_ok:
            reason = "balance volatility, no expansion"
        else:
            reason = "edge signal negative"

        edge_section = edge_line if edge is not None else ""
        return (
            header
            + edge_section
            + f"\n→ NO-TRADE\n"
            f"Reason: {reason}"
        )

    else:  # UNCERTAIN
        if edge is not None:
            n = edge.get("n", 0)
            edge_signal = edge.get("edge_signal", "no data")
            uncertain_edge = f"\nA7 Edge: n={n} ({edge_signal})\n"
        else:
            uncertain_edge = "\nA7 Edge: n=0 (no data)\n"

        return (
            header
            + uncertain_edge
            + "\n→ UNCERTAIN — use judgment"
        )


# ---------------------------------------------------------------------------
# Bar fetching
# ---------------------------------------------------------------------------

def fetch_latest_bars(api, symbol: str, target_date: date, n: int = 60) -> list:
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
            if ts.hour * 60 + ts.minute >= MARKET_OPEN_MIN:
                bars.append({
                    "open":   c["open"],
                    "high":   c["high"],
                    "low":    c["low"],
                    "close":  c["close"],
                    "volume": c["volume"],
                    "ts":     ts,
                })
        return bars[-n:] if len(bars) > n else bars
    except OAuthError as e:
        _log(f"OAuth error: {e}", error=True)
        if not _oauth_alert_sent:
            _oauth_alert_sent = True
            msg = (
                f"\U0001f534 Schwab OAuth Error (setup_detector)\n"
                f"{e}\n\n"
                f"Run: python scripts/schwab_auth.py"
            )
            _send_telegram(msg, os.getenv("TELEGRAM_BOT_TOKEN", ""), os.getenv("TELEGRAM_CHAT_ID", ""))
        return []
    except Exception as e:
        _log(f"Bar fetch error: {e}", error=True)
        return []


# ---------------------------------------------------------------------------
# Edge table loading
# ---------------------------------------------------------------------------

def _load_edge_table() -> dict:
    if not EDGE_TABLE_PATH.exists():
        _log("WARNING: edge table not found", error=True)
        return {}
    try:
        return json.loads(EDGE_TABLE_PATH.read_text())
    except Exception as e:
        _log(f"WARNING: could not load edge table: {e}", error=True)
        return {}


def _load_pattern_edge() -> dict:
    """Load pattern edge table (fail-open — returns {} if missing or unreadable)."""
    if not PATTERN_EDGE_PATH.exists():
        _log("INFO: pattern_edge.json not found — falling back to tag-based edge only")
        return {}
    try:
        data = json.loads(PATTERN_EDGE_PATH.read_text())
        entries = data.get("entries", {})
        _log(f"Loaded pattern_edge.json: {len(entries)} pattern key(s)")
        return entries
    except Exception as e:
        _log(f"WARNING: could not load pattern_edge.json: {e}", error=True)
        return {}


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
    except Exception as e:
        _log(f"Telegram send failed: {e}", error=True)


# ---------------------------------------------------------------------------
# Alert persistence
# ---------------------------------------------------------------------------

def _persist_alert(setup: DetectedSetup, edge, recommendation: str,
                   symbol: str, dry_run: bool) -> None:
    """Write fired alert to alerts table in bars.db. Fail-open."""
    try:
        edge_signal = edge["edge_signal"] if edge else None
        expectancy  = edge["expectancy"]  if edge else None
        win_rate    = edge["win_rate"]    if edge else None
        with SessionLocal() as session:
            alert = Alert(
                symbol          = symbol,
                fired_at        = setup.trigger_bar_ts,
                pattern_type    = setup.pattern_type,
                direction       = setup.direction,
                reference_level = setup.reference_level,
                current_price   = setup.current_price,
                location_tag    = setup.location_tag,
                acceptance_type = setup.acceptance_type,
                setup_tag       = setup.setup_tag,
                market_state    = setup.market_state,
                auction_state   = setup.auction_state,
                edge_signal     = edge_signal,
                expectancy      = expectancy,
                win_rate        = win_rate,
                recommendation  = recommendation,
                dry_run         = 1 if dry_run else 0,
            )
            session.add(alert)
            session.commit()
            _log(f"Alert persisted: id={alert.id}")
    except Exception as e:
        _log(f"WARNING: failed to persist alert: {e}", error=True)


# ---------------------------------------------------------------------------
# Market hours check
# ---------------------------------------------------------------------------

def _is_market_hours() -> bool:
    now_local = datetime.now()
    if now_local.weekday() >= 5:   # Saturday=5, Sunday=6
        return False
    total_min = now_local.hour * 60 + now_local.minute
    return MARKET_OPEN_MIN <= total_min <= MARKET_CLOSE_MIN


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Real-time setup alerting daemon")
    parser.add_argument("--symbol", default="TSLA")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print alerts to stdout instead of sending Telegram")
    args = parser.parse_args()

    load_dotenv(REPO / ".env")

    if is_kill_switch_active():
        _log("KILL SWITCH ACTIVE — aborting.", error=True)
        sys.exit(1)

    edge_table   = _load_edge_table()
    pattern_edge = _load_pattern_edge()
    Base.metadata.create_all(engine)  # ensures alerts table exists

    oauth = SchwabOAuthClient.from_env()
    api   = SchwabApiClient(oauth)

    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat_id   = os.getenv("TELEGRAM_CHAT_ID", "")

    recent_alerts: dict = {}
    bar_index = 0

    _log(f"{args.symbol} | dry_run={args.dry_run}")
    _log("Market hours 06:25–13:05 Pacific | polling every 60s")

    while _is_market_hours():
        if is_kill_switch_active():
            _log("Kill switch activated — stopping.")
            break

        bars = fetch_latest_bars(api, args.symbol, date.today(), n=60)

        _log(f"poll #{bar_index}  bars={len(bars)}")

        if bars:
            vwap       = compute_session_vwap(bars)
            market_st  = _compute_market_state_live(bars)
            auction_st = _compute_auction_state_live(bars[-1]["ts"])
            current_px = bars[-1]["close"]

            setups = detect_setups(bars, vwap, market_st, auction_st,
                                   recent_alerts=recent_alerts, bar_index=bar_index)

            for setup in setups:
                if not is_duplicate(setup, recent_alerts, bar_index, current_px):
                    edge           = lookup_edge(edge_table, _build_query_tags(setup))
                    recommendation = make_recommendation(setup, edge, pattern_edge)

                    # Gate 2 — level proximity check (WF31)
                    recommendation = apply_gate2(
                        recommendation, setup.current_price, args.symbol, date.today()
                    )

                    # Use pattern edge data in message when it overrides tag edge
                    pattern_key = f"{setup.pattern_type}_{setup.direction}"
                    pe = (pattern_edge or {}).get(pattern_key)
                    effective_edge = pe if (pe and pe.get("edge_signal") in ("POSITIVE_EDGE", "NEGATIVE_EDGE")) else edge
                    message        = format_alert(args.symbol, setup, effective_edge, recommendation)

                    # Telegram suppression: only TRADE sends a notification.
                    # UNCERTAIN → stored silently (no Telegram).
                    # NO-TRADE  → dropped silently (not stored).
                    if recommendation == "TRADE":
                        if args.dry_run:
                            print(message)
                            print("---")
                        elif bot_token and chat_id:
                            _send_telegram(message, bot_token, chat_id)
                        else:
                            _log("No Telegram creds — dry output:")
                            print(message)
                    elif args.dry_run and recommendation == "UNCERTAIN":
                        # In dry-run mode, print suppressed alerts for visibility
                        print(f"[suppressed-UNCERTAIN] {args.symbol} {setup.pattern_type} {setup.direction}")
                        print("---")

                    key = _make_dedup_key(setup)
                    recent_alerts[key] = AlertRecord(
                        dedup_key=key,
                        bar_index_at_alert=bar_index,
                        reference_level=setup.reference_level,
                    )

                    # Persist TRADE and UNCERTAIN; drop NO-TRADE silently
                    if recommendation in ("TRADE", "UNCERTAIN"):
                        _persist_alert(setup, edge, recommendation, args.symbol, args.dry_run)

        bar_index += 1
        time.sleep(POLL_INTERVAL_SEC)

    _log("Market hours ended — exiting.")


if __name__ == "__main__":
    main()
