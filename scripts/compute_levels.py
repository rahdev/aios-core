#!/usr/bin/env python3
"""Level Detection Engine — WF31.

Reads 1-min bar data from bars.db, computes key price zones with significance
scoring, identifies no-trade (chop) zones, and writes results to the `levels`
and `market_state_signals` tables for consumption by WF32 and setup_detector.

Two modes:
  eod       — runs at 4:05 PM ET (post-close); detects levels for next session
  premarket — runs at 9:15 AM ET; updates premarket_status on existing levels

Usage:
    python scripts/compute_levels.py --mode eod [--symbol TSLA] [--dry-run]
    python scripts/compute_levels.py --mode premarket [--symbol TSLA] [--dry-run]

Fail-open: if bars.db has no data for today's date, logs a warning and exits
cleanly. Never raises to launchd.
"""

import argparse
import json
import os
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import requests
from core_os.db.engine import SessionLocal, engine
from core_os.db.models import Base, Level, MarketStateSignal
from core_os.safety.kill_switch import is_kill_switch_active
from sqlalchemy import text

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

REPO = Path(__file__).resolve().parent.parent

# Zone width defaults
MULTI_TOUCH_BAND_PCT = 0.0015   # ±0.15% — cluster band for multi-touch zones
SINGLE_TOUCH_BAND_PCT = 0.0010  # ±0.10% — default band for single-touch levels

# Swing detection: N bars required on each side for confirmation
SWING_CONFIRM_BARS = 5

# Minimum significance to emit a top-5 zone
MIN_LEVELS_TO_EMIT = 5

# Chop zone: adjacent levels within 2× ATR are flagged not tradeable
CHOP_ATR_MULTIPLIER = 2.0

# Minimum touches to score above baseline
MULTI_TOUCH_MIN = 2

# Recency weight: last 5 days treated as 1.5×, older as 1.0×
RECENCY_WINDOW_DAYS = 5
RECENCY_WEIGHT = 1.5

# Round number scoring bonus
ROUND_NUMBER_BONUS = 0.5

# Type bonuses that ensure PDH/PDL always in candidate set
TYPE_BONUS = {
    "PDH": 2.0,
    "PDL": 2.0,
    "PDC": 1.0,
    "today_high": 1.0,
    "today_low": 1.0,
    "week_high": 1.5,
    "week_low": 1.5,
    "swing_high": 0.0,
    "swing_low": 0.0,
    "vwap": 0.5,
    "round_number": 0.0,
}

# Bars are stored as naive UTC-8 (fixed, not DST-aware — see migrate_bars_to_sqlite.py).
# We convert to ET (DST-aware) before applying market-hour filters so the first
# hour of every summer session is not silently excluded.
_ET = ZoneInfo("America/New_York")
_UTC8_OFFSET = timedelta(hours=8)

# Market session in ET minutes-of-day
MARKET_OPEN_MIN_ET  = 9 * 60 + 30   # 570 — 9:30 AM ET
MARKET_CLOSE_MIN_ET = 16 * 60        # 960 — 4:00 PM ET

# Premarket window in ET minutes-of-day: 4:00 AM – 9:15 AM ET
PREMARKET_START_MIN_ET = 4 * 60      # 240
PREMARKET_END_MIN_ET   = 9 * 60 + 15 # 555


def _et_minutes(ts: datetime) -> int:
    """Return ET minute-of-day for a naive UTC-8 stored timestamp."""
    utc_ts = (ts + _UTC8_OFFSET).replace(tzinfo=ZoneInfo("UTC"))
    et_ts = utc_ts.astimezone(_ET)
    return et_ts.hour * 60 + et_ts.minute


# ---------------------------------------------------------------------------
# Logging helper
# ---------------------------------------------------------------------------

def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[compute_levels] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)


# ---------------------------------------------------------------------------
# Bar loading from bars.db
# ---------------------------------------------------------------------------

def load_bars_for_date(symbol: str, trade_date: str) -> list[dict]:
    """Load all 1-min bars for symbol on trade_date from bars.db.

    Returns list of dicts with keys: open, high, low, close, volume, ts.
    Timestamps are naive PST datetimes.
    """
    with SessionLocal() as session:
        rows = session.execute(
            text(
                "SELECT open, high, low, close, volume, timestamp "
                "FROM bars "
                "WHERE symbol = :sym AND date = :dt "
                "ORDER BY timestamp ASC"
            ),
            {"sym": symbol, "dt": trade_date},
        ).fetchall()
    return [
        {
            "open":   float(r[0]),
            "high":   float(r[1]),
            "low":    float(r[2]),
            "close":  float(r[3]),
            "volume": int(r[4]),
            "ts":     r[5] if isinstance(r[5], datetime) else datetime.fromisoformat(str(r[5])),
        }
        for r in rows
    ]


def load_bars_for_date_range(symbol: str, start_date: str, end_date: str) -> dict[str, list[dict]]:
    """Load 1-min bars grouped by date for a symbol over a date range.

    Returns {date_str: [bar, ...]} dict ordered by timestamp within each date.
    """
    with SessionLocal() as session:
        rows = session.execute(
            text(
                "SELECT date, open, high, low, close, volume, timestamp "
                "FROM bars "
                "WHERE symbol = :sym AND date >= :start AND date <= :end "
                "ORDER BY timestamp ASC"
            ),
            {"sym": symbol, "start": start_date, "end": end_date},
        ).fetchall()

    by_date: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_date[str(r[0])].append({
            "open":   float(r[1]),
            "high":   float(r[2]),
            "low":    float(r[3]),
            "close":  float(r[4]),
            "volume": int(r[5]),
            "ts":     r[6] if isinstance(r[6], datetime) else datetime.fromisoformat(str(r[6])),
        })
    return dict(by_date)


# ---------------------------------------------------------------------------
# Daily aggregation helpers
# ---------------------------------------------------------------------------

def daily_summary(bars: list[dict]) -> dict | None:
    """Compute daily high, low, close, VWAP for a list of 1-min bars.

    Only considers regular-session bars (MARKET_OPEN_MIN_ET <= _et_minutes(t) < MARKET_CLOSE_MIN_ET).
    Returns None if no regular-session bars found.
    """
    session_bars = [
        b for b in bars
        if MARKET_OPEN_MIN_ET <= _et_minutes(b["ts"]) < MARKET_CLOSE_MIN_ET
    ]
    if not session_bars:
        return None

    day_high  = max(b["high"]  for b in session_bars)
    day_low   = min(b["low"]   for b in session_bars)
    day_close = session_bars[-1]["close"]

    # VWAP
    total_pv  = sum((b["high"] + b["low"] + b["close"]) / 3.0 * b["volume"] for b in session_bars)
    total_vol = sum(b["volume"] for b in session_bars)
    vwap = total_pv / total_vol if total_vol > 0 else None

    # ATR proxy: high - low
    atr = day_high - day_low

    return {
        "high":  day_high,
        "low":   day_low,
        "close": day_close,
        "vwap":  vwap,
        "atr":   atr,
    }


# ---------------------------------------------------------------------------
# Swing detection
# ---------------------------------------------------------------------------

def detect_swing_highs(bars: list[dict], n: int = SWING_CONFIRM_BARS) -> list[float]:
    """Find intraday swing high prices (local max with n-bar confirmation each side).

    Only considers regular-session bars (MARKET_OPEN_MIN_ET <= _et_minutes(t) < MARKET_CLOSE_MIN_ET).
    """
    session_bars = [
        b for b in bars
        if MARKET_OPEN_MIN_ET <= _et_minutes(b["ts"]) < MARKET_CLOSE_MIN_ET
    ]
    highs = [b["high"] for b in session_bars]
    results = []
    for i in range(n, len(highs) - n):
        pivot = highs[i]
        left_ok  = all(highs[i - k] < pivot for k in range(1, n + 1))
        right_ok = all(highs[i + k] < pivot for k in range(1, n + 1))
        if left_ok and right_ok:
            results.append(pivot)
    return results


def detect_swing_lows(bars: list[dict], n: int = SWING_CONFIRM_BARS) -> list[float]:
    """Find intraday swing low prices (local min with n-bar confirmation each side).

    Only considers regular-session bars (MARKET_OPEN_MIN_ET <= _et_minutes(t) < MARKET_CLOSE_MIN_ET).
    """
    session_bars = [
        b for b in bars
        if MARKET_OPEN_MIN_ET <= _et_minutes(b["ts"]) < MARKET_CLOSE_MIN_ET
    ]
    lows = [b["low"] for b in session_bars]
    results = []
    for i in range(n, len(lows) - n):
        pivot = lows[i]
        left_ok  = all(lows[i - k] > pivot for k in range(1, n + 1))
        right_ok = all(lows[i + k] > pivot for k in range(1, n + 1))
        if left_ok and right_ok:
            results.append(pivot)
    return results


# ---------------------------------------------------------------------------
# Multi-touch zone clustering
# ---------------------------------------------------------------------------

def cluster_price_touches(prices: list[float], band_pct: float = MULTI_TOUCH_BAND_PCT) -> list[dict]:
    """Cluster a list of price points into zones based on proximity band.

    Each cluster becomes a zone with centroid, zone_low, zone_high, touch_count.
    Iterative merge: any two prices within band_pct of each other's centroid are
    grouped together. Runs until stable.
    """
    if not prices:
        return []

    # Sort prices and merge nearby ones
    sorted_prices = sorted(prices)
    clusters: list[list[float]] = []

    for p in sorted_prices:
        merged = False
        for cluster in clusters:
            centroid = sum(cluster) / len(cluster)
            if abs(p - centroid) / max(centroid, 1e-9) <= band_pct:
                cluster.append(p)
                merged = True
                break
        if not merged:
            clusters.append([p])

    result = []
    for cluster in clusters:
        centroid = sum(cluster) / len(cluster)
        result.append({
            "price_centroid": centroid,
            "zone_low":       centroid * (1 - band_pct),
            "zone_high":      centroid * (1 + band_pct),
            "touch_count":    len(cluster),
        })
    return result


# ---------------------------------------------------------------------------
# Significance scoring
# ---------------------------------------------------------------------------

def score_level(
    level_type: str,
    touch_count: int,
    recency_weight: float = 1.0,
    is_round_number: bool = False,
) -> float:
    """Compute significance score for a level candidate.

    Formula: base_touch_score × recency_weight + type_bonus + round_bonus
    """
    base = float(touch_count) * recency_weight
    type_bonus = TYPE_BONUS.get(level_type, 0.0)
    round_bonus = ROUND_NUMBER_BONUS if is_round_number else 0.0
    return base + type_bonus + round_bonus


# ---------------------------------------------------------------------------
# Round number detection
# ---------------------------------------------------------------------------

def find_round_numbers(reference_price: float, n: int = 3) -> list[float]:
    """Return the n nearest round $1 prices to reference_price.

    Also includes the nearest $5 and $10 boundaries if different.
    """
    base = round(reference_price)
    rounds = set()
    for delta in range(-n, n + 1):
        rounds.add(float(base + delta))
    # $5 boundaries
    five_base = round(reference_price / 5) * 5
    for delta in range(-1, 2):
        rounds.add(float(five_base + delta * 5))
    # $10 boundaries
    ten_base = round(reference_price / 10) * 10
    rounds.add(float(ten_base))
    return sorted(rounds)


def is_round_number(price: float) -> bool:
    """True if price is an integer or multiple of $5 or $10."""
    if abs(price - round(price)) < 0.01:
        return True
    if abs(price % 5) < 0.01 or abs(price % 5 - 5) < 0.01:
        return True
    return False


# ---------------------------------------------------------------------------
# ATR computation
# ---------------------------------------------------------------------------

def compute_10day_avg_atr(daily_summaries: list[dict]) -> float | None:
    """Average ATR (high - low) over the last 10 trading days."""
    recent = daily_summaries[-10:]
    if not recent:
        return None
    atrs = [d["atr"] for d in recent if d.get("atr") is not None]
    return sum(atrs) / len(atrs) if atrs else None


# ---------------------------------------------------------------------------
# Chop zone detection
# ---------------------------------------------------------------------------

# Structural levels that are always tradeable regardless of chop detection
# today_high/today_low = current session's absolute H/L (guaranteed in output)
# Combined types (e.g. "PDL/PDC") inherit the structural guarantee.
_ALWAYS_TRADEABLE = {"PDH", "PDL", "PDC", "today_high", "today_low",
                     "PDH/PDC", "PDL/PDC"}


def flag_chop_zones(candidates: list[dict], avg_atr: float | None) -> list[dict]:
    """Flag zones as is_tradeable=False if between adjacent high-touch levels
    within 2× ATR.

    PDH/PDL/PDC are never marked as chop — they represent structural session
    boundaries that are always valid trade locations.

    Mutates each candidate dict in place, adding 'is_tradeable' key.
    Returns the same list.
    """
    for c in candidates:
        c.setdefault("is_tradeable", True)

    if avg_atr is None or avg_atr <= 0:
        return candidates

    chop_threshold = CHOP_ATR_MULTIPLIER * avg_atr
    sorted_by_price = sorted(candidates, key=lambda x: x["price_centroid"])

    for i in range(len(sorted_by_price) - 1):
        lo = sorted_by_price[i]
        hi = sorted_by_price[i + 1]
        price_gap = hi["price_centroid"] - lo["price_centroid"]
        if price_gap <= chop_threshold:
            # Both levels are "high touch" (multi-touch)
            if lo["touch_count"] >= MULTI_TOUCH_MIN and hi["touch_count"] >= MULTI_TOUCH_MIN:
                # Structural levels are never chop — only flag interior swing zones
                if lo.get("level_type") not in _ALWAYS_TRADEABLE:
                    lo["is_tradeable"] = False
                if hi.get("level_type") not in _ALWAYS_TRADEABLE:
                    hi["is_tradeable"] = False

    return candidates


# ---------------------------------------------------------------------------
# Setup types tagging
# ---------------------------------------------------------------------------

def _tag_setup_types(level_type: str, touch_count: int) -> list[str]:
    """Return a list of setup type strings applicable to this level."""
    types = []
    if level_type in ("PDH", "PDL", "week_high", "week_low", "swing_high", "swing_low",
                      "today_high", "today_low"):
        types.append("breakout")
    if level_type in ("PDH", "PDL", "swing_high", "swing_low",
                      "today_high", "today_low") and touch_count >= MULTI_TOUCH_MIN:
        types.append("trap")
    return types


# ---------------------------------------------------------------------------
# Main level detection (EOD mode)
# ---------------------------------------------------------------------------

def compute_levels_eod(
    symbol: str,
    target_date: str,
    bars_by_date: dict[str, list[dict]],
) -> tuple[list[dict], dict]:
    """Detect price zones for next session from EOD data.

    Args:
        symbol: ticker symbol
        target_date: YYYY-MM-DD — the date whose levels we are computing
        bars_by_date: {date_str: [bar, ...]} for target_date and prior days

    Returns:
        (level_candidates, market_signals) where level_candidates is a list of
        dicts (up to MIN_LEVELS_TO_EMIT) and market_signals is a dict of signal
        values to persist.
    """
    sorted_dates = sorted(bars_by_date.keys())

    # Build daily summaries
    summaries: dict[str, dict] = {}
    for d, bars in bars_by_date.items():
        s = daily_summary(bars)
        if s is not None:
            summaries[d] = s

    if target_date not in summaries:
        _log(f"WARNING: no regular-session bars found for {target_date}", error=True)
        return [], {}

    today_summary = summaries[target_date]
    prior_dates = [d for d in sorted_dates if d < target_date]

    # PDH / PDL / PDC — from target_date's own session (the session that just ended).
    # We are computing levels for the NEXT trading day (persist_date), so the "prior day"
    # is target_date itself, not the day before it.
    pdh = today_summary["high"]
    pdl = today_summary["low"]
    pdc = today_summary["close"]

    # Prior week high/low — rolling 5-day max/min
    last_5_dates = prior_dates[-5:]
    week_high = week_low = None
    week_daily_ranges = []
    if last_5_dates:
        week_high = max(summaries[d]["high"] for d in last_5_dates if d in summaries)
        week_low  = min(summaries[d]["low"]  for d in last_5_dates if d in summaries)
        week_daily_ranges = [
            (summaries[d]["high"] - summaries[d]["low"]) / summaries[d]["close"] * 100
            for d in last_5_dates
            if d in summaries and summaries[d]["close"] > 0
        ]

    # Collect all price touches for clustering
    touch_prices: list[float] = []
    swing_high_prices: list[float] = []
    swing_low_prices: list[float] = []

    # Today's session bars for swing detection
    today_bars = bars_by_date.get(target_date, [])

    # Swing detection from today's session
    swing_highs = detect_swing_highs(today_bars)
    swing_lows  = detect_swing_lows(today_bars)
    swing_high_prices.extend(swing_highs)
    swing_low_prices.extend(swing_lows)
    # Include today's swing points in touch pool so cluster scoring counts them
    touch_prices.extend(swing_highs)
    touch_prices.extend(swing_lows)
    if today_summary:
        touch_prices.append(today_summary["high"])
        touch_prices.append(today_summary["low"])

    # Add prior-day absolute H/L to touch pool for clustering.
    # Using only daily H/L (not per-day swing points) prevents touch-count
    # inflation where 5 days × 30+ swing detections overwhelm the pool.
    for d in prior_dates[-5:]:
        s = summaries.get(d)
        if s:
            touch_prices.append(s["high"])
            touch_prices.append(s["low"])

    if pdh is not None:
        touch_prices.append(pdh)
    if pdl is not None:
        touch_prices.append(pdl)

    # Cluster all touches to find multi-touch zones
    clusters = cluster_price_touches(touch_prices, band_pct=MULTI_TOUCH_BAND_PCT)

    # Collect level candidates
    candidates: list[dict] = []

    # --- Absolute session boundaries (always included regardless of touch count) ---
    current_price = today_summary["close"]

    if pdh is not None:
        # Check if PDH already captured in a cluster
        pdh_cluster = _find_matching_cluster(pdh, clusters, MULTI_TOUCH_BAND_PCT)
        tc = pdh_cluster["touch_count"] if pdh_cluster else 1
        centroid = pdh_cluster["price_centroid"] if pdh_cluster else pdh
        band = MULTI_TOUCH_BAND_PCT if tc >= MULTI_TOUCH_MIN else SINGLE_TOUCH_BAND_PCT
        candidates.append({
            "level_type":         "PDH",
            "price_centroid":     centroid,
            "zone_low":           centroid * (1 - band),
            "zone_high":          centroid * (1 + band),
            "touch_count":        tc,
            "significance_score": score_level("PDH", tc, recency_weight=RECENCY_WEIGHT),
            "is_tradeable":       True,
            "setup_types":        _tag_setup_types("PDH", tc),
        })

    if pdl is not None:
        pdl_cluster = _find_matching_cluster(pdl, clusters, MULTI_TOUCH_BAND_PCT)
        tc = pdl_cluster["touch_count"] if pdl_cluster else 1
        centroid = pdl_cluster["price_centroid"] if pdl_cluster else pdl
        band = MULTI_TOUCH_BAND_PCT if tc >= MULTI_TOUCH_MIN else SINGLE_TOUCH_BAND_PCT
        candidates.append({
            "level_type":         "PDL",
            "price_centroid":     centroid,
            "zone_low":           centroid * (1 - band),
            "zone_high":          centroid * (1 + band),
            "touch_count":        tc,
            "significance_score": score_level("PDL", tc, recency_weight=RECENCY_WEIGHT),
            "is_tradeable":       True,
            "setup_types":        _tag_setup_types("PDL", tc),
        })

    if pdc is not None:
        pdc_cluster = _find_matching_cluster(pdc, clusters, MULTI_TOUCH_BAND_PCT)
        tc = pdc_cluster["touch_count"] if pdc_cluster else 1
        centroid = pdc_cluster["price_centroid"] if pdc_cluster else pdc
        band = MULTI_TOUCH_BAND_PCT if tc >= MULTI_TOUCH_MIN else SINGLE_TOUCH_BAND_PCT
        pdc_zone_low  = centroid * (1 - band)
        pdc_zone_high = centroid * (1 + band)
        # When PDC overlaps PDL/PDH, annotate the existing candidate rather than adding a
        # duplicate zone. This preserves the "close at low/high" context for WF32 without
        # emitting an identical line in the Telegram output.
        overlap_candidate = next(
            (c for c in candidates
             if pdc_zone_low < c["zone_high"] and pdc_zone_high > c["zone_low"]),
            None,
        )
        if overlap_candidate:
            existing_type = overlap_candidate["level_type"]
            overlap_candidate["level_type"] = f"{existing_type}/PDC"
        else:
            candidates.append({
                "level_type":         "PDC",
                "price_centroid":     centroid,
                "zone_low":           pdc_zone_low,
                "zone_high":          pdc_zone_high,
                "touch_count":        tc,
                "significance_score": score_level("PDC", tc, recency_weight=RECENCY_WEIGHT),
                "is_tradeable":       True,
                "setup_types":        _tag_setup_types("PDC", tc),
            })

    # --- Prior week high / low ---
    if week_high is not None and (pdh is None or abs(week_high - pdh) > current_price * SINGLE_TOUCH_BAND_PCT):
        wh_cluster = _find_matching_cluster(week_high, clusters, MULTI_TOUCH_BAND_PCT)
        tc = wh_cluster["touch_count"] if wh_cluster else 1
        centroid = wh_cluster["price_centroid"] if wh_cluster else week_high
        band = MULTI_TOUCH_BAND_PCT if tc >= MULTI_TOUCH_MIN else SINGLE_TOUCH_BAND_PCT
        candidates.append({
            "level_type":         "week_high",
            "price_centroid":     centroid,
            "zone_low":           centroid * (1 - band),
            "zone_high":          centroid * (1 + band),
            "touch_count":        tc,
            "significance_score": score_level("week_high", tc, recency_weight=RECENCY_WEIGHT),
            "is_tradeable":       True,
            "setup_types":        _tag_setup_types("week_high", tc),
        })

    if week_low is not None and (pdl is None or abs(week_low - pdl) > current_price * SINGLE_TOUCH_BAND_PCT):
        wl_cluster = _find_matching_cluster(week_low, clusters, MULTI_TOUCH_BAND_PCT)
        tc = wl_cluster["touch_count"] if wl_cluster else 1
        centroid = wl_cluster["price_centroid"] if wl_cluster else week_low
        band = MULTI_TOUCH_BAND_PCT if tc >= MULTI_TOUCH_MIN else SINGLE_TOUCH_BAND_PCT
        candidates.append({
            "level_type":         "week_low",
            "price_centroid":     centroid,
            "zone_low":           centroid * (1 - band),
            "zone_high":          centroid * (1 + band),
            "touch_count":        tc,
            "significance_score": score_level("week_low", tc, recency_weight=RECENCY_WEIGHT),
            "is_tradeable":       True,
            "setup_types":        _tag_setup_types("week_low", tc),
        })

    # --- Today's session absolute high / low (guaranteed structural levels) ---
    # Added before swing detection so swing dedup can exclude zones already covered here.
    # Uses today_high/today_low types so they always appear in the guaranteed output set.
    for extreme_price, level_type in [
        (today_summary["high"], "today_high"),
        (today_summary["low"],  "today_low"),
    ]:
        ext_cluster = _find_matching_cluster(extreme_price, clusters, MULTI_TOUCH_BAND_PCT)
        tc = ext_cluster["touch_count"] if ext_cluster else 1
        centroid = ext_cluster["price_centroid"] if ext_cluster else extreme_price
        band = MULTI_TOUCH_BAND_PCT if tc >= MULTI_TOUCH_MIN else SINGLE_TOUCH_BAND_PCT
        new_zone_low  = centroid * (1 - band)
        new_zone_high = centroid * (1 + band)
        if not _zone_overlaps(new_zone_low, new_zone_high, candidates):
            candidates.append({
                "level_type":         level_type,
                "price_centroid":     centroid,
                "zone_low":           new_zone_low,
                "zone_high":          new_zone_high,
                "touch_count":        tc,
                "significance_score": score_level(level_type, tc),
                "is_tradeable":       True,
                "setup_types":        _tag_setup_types(level_type, tc),
            })

    # --- Intraday swing highs / lows from today's session ---
    # Use zone-boundary overlap so adjacent detected swings don't produce duplicate zones.
    for sh_price in swing_high_prices:
        sh_cluster = _find_matching_cluster(sh_price, clusters, MULTI_TOUCH_BAND_PCT)
        tc = sh_cluster["touch_count"] if sh_cluster else 1
        centroid = sh_cluster["price_centroid"] if sh_cluster else sh_price
        band = MULTI_TOUCH_BAND_PCT if tc >= MULTI_TOUCH_MIN else SINGLE_TOUCH_BAND_PCT
        new_zone_low  = centroid * (1 - band)
        new_zone_high = centroid * (1 + band)
        if _zone_overlaps(new_zone_low, new_zone_high, candidates):
            continue
        candidates.append({
            "level_type":         "swing_high",
            "price_centroid":     centroid,
            "zone_low":           new_zone_low,
            "zone_high":          new_zone_high,
            "touch_count":        tc,
            "significance_score": score_level("swing_high", tc),
            "is_tradeable":       True,
            "setup_types":        _tag_setup_types("swing_high", tc),
        })

    for sl_price in swing_low_prices:
        sl_cluster = _find_matching_cluster(sl_price, clusters, MULTI_TOUCH_BAND_PCT)
        tc = sl_cluster["touch_count"] if sl_cluster else 1
        centroid = sl_cluster["price_centroid"] if sl_cluster else sl_price
        band = MULTI_TOUCH_BAND_PCT if tc >= MULTI_TOUCH_MIN else SINGLE_TOUCH_BAND_PCT
        new_zone_low  = centroid * (1 - band)
        new_zone_high = centroid * (1 + band)
        if _zone_overlaps(new_zone_low, new_zone_high, candidates):
            continue
        candidates.append({
            "level_type":         "swing_low",
            "price_centroid":     centroid,
            "zone_low":           new_zone_low,
            "zone_high":          new_zone_high,
            "touch_count":        tc,
            "significance_score": score_level("swing_low", tc),
            "is_tradeable":       True,
            "setup_types":        _tag_setup_types("swing_low", tc),
        })

    # --- Multi-touch zones not yet represented ---
    for clust in clusters:
        if clust["touch_count"] < MULTI_TOUCH_MIN:
            continue
        if _already_covered(clust["price_centroid"], candidates, MULTI_TOUCH_BAND_PCT):
            continue
        tc = clust["touch_count"]
        centroid = clust["price_centroid"]
        candidates.append({
            "level_type":         "swing_high",   # generic — dominant type for unlabelled cluster
            "price_centroid":     centroid,
            "zone_low":           centroid * (1 - MULTI_TOUCH_BAND_PCT),
            "zone_high":          centroid * (1 + MULTI_TOUCH_BAND_PCT),
            "touch_count":        tc,
            "significance_score": score_level("swing_high", tc),
            "is_tradeable":       True,
            "setup_types":        ["trap", "breakout"],
        })

    # --- VWAP ---
    vwap = today_summary.get("vwap")
    if vwap is not None and not _already_covered(vwap, candidates, MULTI_TOUCH_BAND_PCT):
        candidates.append({
            "level_type":         "vwap",
            "price_centroid":     vwap,
            "zone_low":           vwap * (1 - SINGLE_TOUCH_BAND_PCT),
            "zone_high":          vwap * (1 + SINGLE_TOUCH_BAND_PCT),
            "touch_count":        1,
            "significance_score": score_level("vwap", 1),
            "is_tradeable":       True,
            "setup_types":        ["trap", "breakout"],
        })

    # --- Round numbers near current price ---
    rounds = find_round_numbers(current_price, n=2)
    for rn in rounds:
        if _already_covered(rn, candidates, MULTI_TOUCH_BAND_PCT):
            continue
        candidates.append({
            "level_type":         "round_number",
            "price_centroid":     rn,
            "zone_low":           rn * (1 - SINGLE_TOUCH_BAND_PCT),
            "zone_high":          rn * (1 + SINGLE_TOUCH_BAND_PCT),
            "touch_count":        1,
            "significance_score": score_level("round_number", 1, is_round_number=True),
            "is_tradeable":       True,
            "setup_types":        [],
        })

    # --- Chop zone detection & is_tradeable flagging ---
    avg_atr = compute_10day_avg_atr(
        [s for d, s in summaries.items() if d <= target_date]
    )
    candidates = flag_chop_zones(candidates, avg_atr)

    # --- Sort by significance and return top N ---
    # PDH/PDL/PDC are always included regardless of score rank.
    # Fill remaining slots with highest-scored non-structural levels.
    candidates.sort(key=lambda x: x["significance_score"], reverse=True)
    guaranteed = [c for c in candidates if c["level_type"] in _ALWAYS_TRADEABLE]
    remaining  = [c for c in candidates if c["level_type"] not in _ALWAYS_TRADEABLE]
    extra_slots = max(0, max(MIN_LEVELS_TO_EMIT, 5) - len(guaranteed))
    top_levels = guaranteed + remaining[:extra_slots]
    top_levels.sort(key=lambda x: x["significance_score"], reverse=True)

    # --- Market state signals ---
    today_range = today_summary["high"] - today_summary["low"]
    avg_atr_10 = compute_10day_avg_atr(
        [s for d, s in summaries.items() if d < target_date]
    )
    atr_expansion_ratio = (today_range / avg_atr_10) if avg_atr_10 and avg_atr_10 > 0 else None

    vwap_distance_pct = None
    above_below_vwap = None
    if vwap:
        vwap_distance_pct = (current_price - vwap) / vwap * 100
        above_below_vwap = "ABOVE" if current_price >= vwap else "BELOW"

    prior_day_range_pct = None
    if pdh is not None and pdl is not None and pdc and pdc > 0:
        prior_day_range_pct = (pdh - pdl) / pdc * 100

    prior_week_avg_range_pct = None
    if week_daily_ranges:
        prior_week_avg_range_pct = sum(week_daily_ranges) / len(week_daily_ranges)

    signals = {
        "atr_expansion_ratio":      atr_expansion_ratio,
        "vwap_distance_pct":        vwap_distance_pct,
        "above_below_vwap":         above_below_vwap,
        "prior_day_range_pct":      prior_day_range_pct,
        "prior_week_high":          week_high,
        "prior_week_low":           week_low,
        "prior_week_avg_range_pct": prior_week_avg_range_pct,
        # Premarket fields — null in EOD mode
        "premarket_flush_level":    None,
        "premarket_reclaim_level":  None,
        "premarket_direction":      None,
        "premarket_trap_detected":  None,
    }

    return top_levels, signals


# ---------------------------------------------------------------------------
# Premarket level status update
# ---------------------------------------------------------------------------

def compute_premarket_status(level: dict, premarket_bars: list[dict]) -> str:
    """Classify a level zone as VALID, BROKEN, or WATCH based on premarket action.

    BROKEN  — at least one premarket bar closed beyond the zone (price moved through)
    WATCH   — premarket price tested the zone but did not close through it
    VALID   — no premarket contact with the zone
    """
    if not premarket_bars:
        return "VALID"

    zone_low  = level["zone_low"]
    zone_high = level["zone_high"]

    touched = False
    for b in premarket_bars:
        # Bar overlaps zone
        if b["low"] <= zone_high and b["high"] >= zone_low:
            touched = True
            # Close broke through (outside zone on either side)
            if b["close"] < zone_low or b["close"] > zone_high:
                return "BROKEN"

    return "WATCH" if touched else "VALID"


def compute_premarket_signals(
    premarket_bars: list[dict],
    prior_close: float | None,
) -> dict:
    """Compute premarket-specific signals from premarket bars.

    Returns dict of premarket_* fields for market_state_signals row.
    """
    if not premarket_bars:
        return {
            "premarket_flush_level":   None,
            "premarket_reclaim_level": None,
            "premarket_direction":     None,
            "premarket_trap_detected": None,
        }

    pm_low  = min(b["low"]  for b in premarket_bars)
    pm_high = max(b["high"] for b in premarket_bars)
    pm_last = premarket_bars[-1]["close"]

    premarket_direction = None
    if prior_close:
        diff_pct = (pm_last - prior_close) / prior_close * 100
        if diff_pct > 0.25:
            premarket_direction = "UP"
        elif diff_pct < -0.25:
            premarket_direction = "DOWN"
        else:
            premarket_direction = "FLAT"

    # Flush = lowest premarket price; reclaim = highest price after the flush bar
    flush_level = pm_low
    flush_idx = next(
        (i for i, b in enumerate(premarket_bars) if b["low"] == pm_low),
        0,
    )
    post_flush_bars = premarket_bars[flush_idx:]
    reclaim_level = max((b["high"] for b in post_flush_bars), default=None)

    trap_detected = None
    if reclaim_level and flush_level and flush_level > 0:
        reclaim_pct = (reclaim_level - flush_level) / flush_level * 100
        trap_detected = reclaim_pct > 0.5

    return {
        "premarket_flush_level":   flush_level,
        "premarket_reclaim_level": reclaim_level,
        "premarket_direction":     premarket_direction,
        "premarket_trap_detected": trap_detected,
    }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _find_matching_cluster(price: float, clusters: list[dict], band_pct: float) -> dict | None:
    """Find the first cluster whose zone contains the given price."""
    for c in clusters:
        if c["zone_low"] <= price <= c["zone_high"]:
            return c
    return None


def _already_covered(price: float, candidates: list[dict], band_pct: float) -> bool:
    """True if price falls within any existing candidate's zone."""
    for c in candidates:
        if c["zone_low"] <= price <= c["zone_high"]:
            return True
    return False


def _zone_overlaps(zone_low: float, zone_high: float, candidates: list[dict]) -> bool:
    """True if the proposed zone overlaps (shares any range) with an existing candidate's zone."""
    for c in candidates:
        if zone_low < c["zone_high"] and zone_high > c["zone_low"]:
            return True
    return False


# ---------------------------------------------------------------------------
# Database persistence
# ---------------------------------------------------------------------------

def persist_levels(
    symbol: str,
    trade_date: str,
    mode: str,
    level_candidates: list[dict],
    dry_run: bool = False,
) -> None:
    """Write level candidates to the levels table.

    Clears existing rows for (symbol, date, mode) before inserting.
    """
    now = datetime.utcnow()
    if dry_run:
        _log(f"[dry-run] Would write {len(level_candidates)} levels for {symbol} {trade_date}")
        for lv in level_candidates:
            _log(
                f"  {lv['level_type']:15s}  "
                f"${lv['zone_low']:.2f}–${lv['zone_high']:.2f}  "
                f"score={lv['significance_score']:.2f}  "
                f"touches={lv['touch_count']}  "
                f"tradeable={lv['is_tradeable']}"
            )
        return

    with SessionLocal() as session:
        # Clear existing rows for this (symbol, date, mode)
        session.execute(
            text("DELETE FROM levels WHERE symbol = :sym AND date = :dt AND mode = :mode"),
            {"sym": symbol, "dt": trade_date, "mode": mode},
        )
        for lv in level_candidates:
            row = Level(
                date               = trade_date,
                symbol             = symbol,
                price_centroid     = lv["price_centroid"],
                zone_low           = lv["zone_low"],
                zone_high          = lv["zone_high"],
                level_type         = lv["level_type"],
                touch_count        = lv["touch_count"],
                significance_score = lv["significance_score"],
                setup_types        = json.dumps(lv.get("setup_types", [])),
                is_tradeable       = bool(lv["is_tradeable"]),
                premarket_status   = lv.get("premarket_status"),
                mode               = mode,
                created_at         = now,
                updated_at         = now,
            )
            session.add(row)
        session.commit()
    _log(f"Persisted {len(level_candidates)} levels for {symbol} {trade_date} mode={mode}")


def persist_market_signals(
    symbol: str,
    trade_date: str,
    mode: str,
    signals: dict,
    dry_run: bool = False,
) -> None:
    """Write market state signals to market_state_signals table.

    Upsert by (symbol, date, mode): delete existing row, then insert.
    """
    now = datetime.utcnow()
    if dry_run:
        _log(f"[dry-run] Would write market_state_signals for {symbol} {trade_date}")
        for k, v in signals.items():
            _log(f"  {k}: {v}")
        return

    with SessionLocal() as session:
        session.execute(
            text(
                "DELETE FROM market_state_signals "
                "WHERE symbol = :sym AND date = :dt AND mode = :mode"
            ),
            {"sym": symbol, "dt": trade_date, "mode": mode},
        )
        row = MarketStateSignal(
            date                     = trade_date,
            symbol                   = symbol,
            mode                     = mode,
            atr_expansion_ratio      = signals.get("atr_expansion_ratio"),
            vwap_distance_pct        = signals.get("vwap_distance_pct"),
            above_below_vwap         = signals.get("above_below_vwap"),
            prior_day_range_pct      = signals.get("prior_day_range_pct"),
            prior_week_high          = signals.get("prior_week_high"),
            prior_week_low           = signals.get("prior_week_low"),
            prior_week_avg_range_pct = signals.get("prior_week_avg_range_pct"),
            premarket_flush_level    = signals.get("premarket_flush_level"),
            premarket_reclaim_level  = signals.get("premarket_reclaim_level"),
            premarket_direction      = signals.get("premarket_direction"),
            premarket_trap_detected  = signals.get("premarket_trap_detected"),
            created_at               = now,
        )
        session.add(row)
        session.commit()
    _log(f"Persisted market_state_signals for {symbol} {trade_date} mode={mode}")


def update_premarket_statuses(
    symbol: str,
    trade_date: str,
    premarket_bars: list[dict],
    dry_run: bool = False,
) -> None:
    """Update premarket_status on all levels for (symbol, date, mode='eod').

    Queries existing EOD levels, computes status for each, and updates in place.
    """
    if dry_run:
        _log(f"[dry-run] Would update premarket_status for {symbol} {trade_date}")
        return

    with SessionLocal() as session:
        rows = session.execute(
            text(
                "SELECT id, zone_low, zone_high FROM levels "
                "WHERE symbol = :sym AND date = :dt AND mode = 'eod'"
            ),
            {"sym": symbol, "dt": trade_date},
        ).fetchall()

        if not rows:
            _log(f"No EOD levels found for {symbol} {trade_date} — skipping premarket update")
            return

        for row in rows:
            level_dict = {"zone_low": float(row[1]), "zone_high": float(row[2])}
            status = compute_premarket_status(level_dict, premarket_bars)
            session.execute(
                text("UPDATE levels SET premarket_status = :status, updated_at = :now WHERE id = :id"),
                {"status": status, "now": datetime.utcnow(), "id": row[0]},
            )
        session.commit()
    _log(f"Updated premarket_status for {symbol} {trade_date}")


# ---------------------------------------------------------------------------
# Telegram notification
# ---------------------------------------------------------------------------

def _send_telegram(text_msg: str, bot_token: str, chat_id: str) -> None:
    if len(text_msg) > 4000:
        text_msg = text_msg[:4000] + "\n\n[truncated]"
    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{bot_token}/sendMessage",
            json={"chat_id": chat_id, "text": text_msg},
            timeout=10,
        )
        if not resp.ok:
            _log(f"Telegram error {resp.status_code}", error=True)
    except Exception as e:
        _log(f"Telegram send failed: {e}", error=True)


def _star_rating(score: float) -> str:
    """Convert significance score to star string."""
    stars = max(1, min(3, round(score)))
    return "★" * stars


def format_eod_telegram(symbol: str, trade_date: str, levels: list[dict]) -> str:
    """Format basic EOD levels Telegram message."""
    lines = [f"📍 {symbol} Levels — {trade_date}"]
    lines.append(f"{len(levels)} zones identified. Full trade plan sending now.")
    lines.append("")

    chop_zones = []
    tradeable_levels = [lv for lv in levels if lv.get("is_tradeable", True)]
    for i, lv in enumerate(tradeable_levels, 1):
        stars = _star_rating(lv["significance_score"])
        tc = lv["touch_count"]
        touch_str = f"  {tc} touch{'es' if tc != 1 else ''}" if tc > 0 else ""
        lines.append(
            f"{i}. ${lv['zone_low']:.2f}–${lv['zone_high']:.2f}  "
            f"{lv['level_type']}  {stars}{touch_str}"
        )

    no_trade = [lv for lv in levels if not lv.get("is_tradeable", True)]
    if no_trade:
        lines.append("")
        for nt in no_trade:
            lines.append(f"🚫 No-trade: ${nt['zone_low']:.2f}–${nt['zone_high']:.2f}")

    return "\n".join(lines)


def format_premarket_telegram(symbol: str, trade_date: str, signals: dict) -> str:
    """Format premarket update Telegram message."""
    lines = [f"🌅 {symbol} Premarket Update — {trade_date}"]
    direction = signals.get("premarket_direction") or "—"
    flush = signals.get("premarket_flush_level")
    reclaim = signals.get("premarket_reclaim_level")
    trap = signals.get("premarket_trap_detected")
    lines.append(f"Direction: {direction}")
    if flush:
        lines.append(f"Flush low: ${flush:.2f}")
    if reclaim:
        lines.append(f"Reclaim high: ${reclaim:.2f}")
    if trap is not None:
        lines.append(f"Trap detected: {'Yes' if trap else 'No'}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _next_trading_date(d: date) -> date:
    """Return the next weekday (Mon–Fri) after d. Skips weekends only — no holiday calendar."""
    next_d = d + timedelta(days=1)
    while next_d.weekday() >= 5:  # 5=Sat, 6=Sun
        next_d += timedelta(days=1)
    return next_d


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Compute price levels for next session")
    parser.add_argument("--mode", choices=["eod", "premarket"], required=True)
    parser.add_argument("--symbol", default="TSLA")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print output to stdout; do not write to DB or send Telegram")
    parser.add_argument("--date", default=None,
                        help="Override source date YYYY-MM-DD (default: today). "
                             "Useful for dry-runs after midnight when bars are from a prior date.")
    args = parser.parse_args()

    load_dotenv(REPO / ".env")

    if is_kill_switch_active():
        _log("KILL SWITCH ACTIVE — aborting.", error=True)
        sys.exit(1)

    Base.metadata.create_all(engine)  # ensure tables exist

    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat_id   = os.getenv("TELEGRAM_CHAT_ID", "")

    source_date = date.fromisoformat(args.date) if args.date else date.today()
    today_str = source_date.isoformat()
    # EOD levels apply to the NEXT trading day — persist under that date so
    # setup_detector Gate 2 finds them when querying date.today() during market hours.
    next_td = _next_trading_date(source_date)
    next_td_str = next_td.isoformat()

    try:
        if args.mode == "eod":
            _run_eod(args.symbol, today_str, next_td_str, bot_token, chat_id, args.dry_run)
        else:
            _run_premarket(args.symbol, today_str, bot_token, chat_id, args.dry_run)
    except Exception as e:
        _log(f"ERROR: {e}", error=True)
        # Fail-open: log and exit cleanly — never raises to launchd
        sys.exit(0)


def _run_eod(symbol: str, today_str: str, next_td_str: str, bot_token: str, chat_id: str, dry_run: bool) -> None:
    """EOD mode: compute levels from today's bars, persist under next trading date.

    Levels are stored under next_td_str so setup_detector Gate 2 finds them
    when querying date.today() during market hours the following session.
    """
    _log(f"EOD mode  symbol={symbol}  source_date={today_str}  persist_date={next_td_str}")

    # Load 15 trading days of bars (more than enough for prior week + 10-day ATR)
    start_dt = (date.today() - timedelta(days=21)).isoformat()
    bars_by_date = load_bars_for_date_range(symbol, start_dt, today_str)

    if not bars_by_date:
        _log(f"WARNING: no bars in DB for {symbol} — exiting cleanly", error=True)
        return

    if today_str not in bars_by_date:
        _log(f"WARNING: no bars for today ({today_str}) — exiting cleanly", error=True)
        return

    level_candidates, signals = compute_levels_eod(symbol, today_str, bars_by_date)

    if not level_candidates:
        _log("WARNING: no levels computed — exiting cleanly", error=True)
        return

    # Persist under next trading date — Gate 2 queries by date.today() during market hours
    persist_levels(symbol, next_td_str, "eod", level_candidates, dry_run=dry_run)
    persist_market_signals(symbol, next_td_str, "eod", signals, dry_run=dry_run)

    message = format_eod_telegram(symbol, next_td_str, level_candidates)
    if dry_run:
        _log("Telegram message (dry-run):")
        print(message)
    elif bot_token and chat_id:
        _send_telegram(message, bot_token, chat_id)
    else:
        _log("No Telegram creds — skipping send")
        print(message)

    _log("EOD run complete")


def _run_premarket(symbol: str, today_str: str, bot_token: str, chat_id: str, dry_run: bool) -> None:
    """Premarket mode: update level statuses and premarket signals."""
    _log(f"Premarket mode  symbol={symbol}  date={today_str}")

    # Load today's bars (includes premarket since bars.db has extended hours data)
    today_bars = load_bars_for_date(symbol, today_str)

    if not today_bars:
        _log(f"WARNING: no bars for today ({today_str}) — exiting cleanly", error=True)
        return

    # Filter to premarket window (ET 4:00 AM – 9:15 AM)
    premarket_bars = [
        b for b in today_bars
        if PREMARKET_START_MIN_ET <= _et_minutes(b["ts"]) < PREMARKET_END_MIN_ET
    ]

    _log(f"Premarket bars found: {len(premarket_bars)}")

    # Get prior close for direction calc
    start_dt = (date.today() - timedelta(days=5)).isoformat()
    bars_by_date = load_bars_for_date_range(symbol, start_dt, today_str)
    prior_dates = sorted(d for d in bars_by_date if d < today_str)
    prior_close = None
    if prior_dates:
        prev_bars = bars_by_date.get(prior_dates[-1], [])
        prev_summary = daily_summary(prev_bars)
        if prev_summary:
            prior_close = prev_summary["close"]

    # Update premarket_status on EOD levels
    update_premarket_statuses(symbol, today_str, premarket_bars, dry_run=dry_run)

    # Compute and persist premarket signals
    pm_signals = compute_premarket_signals(premarket_bars, prior_close)
    # Load existing EOD signals to preserve EOD fields
    existing_signals: dict = {}
    if not dry_run:
        with SessionLocal() as session:
            row = session.execute(
                text(
                    "SELECT atr_expansion_ratio, vwap_distance_pct, above_below_vwap, "
                    "prior_day_range_pct, prior_week_high, prior_week_low, "
                    "prior_week_avg_range_pct "
                    "FROM market_state_signals "
                    "WHERE symbol = :sym AND date = :dt AND mode = 'eod'"
                ),
                {"sym": symbol, "dt": today_str},
            ).fetchone()
            if row:
                existing_signals = {
                    "atr_expansion_ratio":      row[0],
                    "vwap_distance_pct":        row[1],
                    "above_below_vwap":         row[2],
                    "prior_day_range_pct":      row[3],
                    "prior_week_high":          row[4],
                    "prior_week_low":           row[5],
                    "prior_week_avg_range_pct": row[6],
                }

    merged_signals = {**existing_signals, **pm_signals}
    persist_market_signals(symbol, today_str, "premarket", merged_signals, dry_run=dry_run)

    message = format_premarket_telegram(symbol, today_str, pm_signals)
    if dry_run:
        _log("Telegram message (dry-run):")
        print(message)
    elif bot_token and chat_id:
        _send_telegram(message, bot_token, chat_id)
    else:
        _log("No Telegram creds — skipping send")
        print(message)

    _log("Premarket run complete")


if __name__ == "__main__":
    main()
