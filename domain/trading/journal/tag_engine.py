"""
Tag engine for auto-computing classification tags on closed trades.

Computes all auto-derived tags from bar data and trade context.
Never touches execution_quality or mistake_tag (manual-only fields).

Public API:
    compute_tags(trades, market_data_dir) -> List[Trade]
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import List, Optional, Tuple

from domain.trading.journal.models import Trade

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def compute_tags(trades: List[Trade], market_data_dir: Path) -> List[Trade]:
    """Compute all auto tags for each trade. Never touches execution_quality or mistake_tag.

    Args:
        trades: List of Trade objects (from FIFO engine).
        market_data_dir: Root directory for market data files
            (e.g. ``artifacts/market_data``).

    Returns:
        New list of Trade objects with auto tags populated.
        The original list is not modified.
    """
    # Group trades by date+symbol for session-level context
    # Build session map: (date, symbol) -> sorted list of trades
    from collections import defaultdict
    session_map: dict = defaultdict(list)
    for t in trades:
        key = (t.open_timestamp.date() if t.open_timestamp else None, t.symbol)
        session_map[key].append(t)

    # Sort each session by open_timestamp ascending
    for key in session_map:
        session_map[key].sort(
            key=lambda t: t.open_timestamp if t.open_timestamp else datetime.min
        )

    result: List[Trade] = []
    for trade in trades:
        trade_date = trade.open_timestamp.date() if trade.open_timestamp else None
        symbol = trade.symbol

        # Load bars for this date/symbol
        candles = _load_bars(trade_date, symbol, market_data_dir) if trade_date else None

        # Session trades sorted by open_timestamp
        session_key = (trade_date, symbol)
        session_trades = session_map.get(session_key, [])

        # Compute tags in dependency order
        auction = _auction_state(trade.open_timestamp) if trade.open_timestamp else ""
        setup = _setup_tag(trade, candles)
        allowed = _trade_allowed(trade, session_trades)
        location = _location_tag(trade, candles)
        market = _market_state(_candles_before_entry(candles, trade))
        acceptance = _acceptance_type(trade, candles, location)
        vwap = _compute_vwap(candles, trade.open_timestamp) if candles and trade.open_timestamp else None
        vwap_cond = _vwap_condition(float(trade.avg_entry_price), vwap)
        sq = _setup_quality(location, market, acceptance, trade, vwap)
        entry = _entry_type(trade, candles)
        dq = _decision_quality(sq, allowed, location, acceptance)
        mae_val, mfe_val = _mae_mfe(trade, candles)

        # Build new trade with tags set
        tagged = Trade(
            trade_id=trade.trade_id,
            symbol=trade.symbol,
            direction=trade.direction,
            open_timestamp=trade.open_timestamp,
            close_timestamp=trade.close_timestamp,
            total_quantity=trade.total_quantity,
            avg_entry_price=trade.avg_entry_price,
            avg_exit_price=trade.avg_exit_price,
            gross_pnl=trade.gross_pnl,
            total_commission=trade.total_commission,
            total_fees=trade.total_fees,
            net_pnl=trade.net_pnl,
            holding_minutes=trade.holding_minutes,
            max_abs_position=trade.max_abs_position,
            entry_fill_ids=list(trade.entry_fill_ids),
            exit_fill_ids=list(trade.exit_fill_ids),
            # Auto tags
            auction_state=auction,
            setup_tag=setup,
            trade_allowed=allowed,
            location_tag=location,
            market_state=market,
            acceptance_type=acceptance,
            setup_quality=sq,
            vwap_condition=vwap_cond,
            entry_type=entry,
            decision_quality=dq,
            mae=mae_val,
            mfe=mfe_val,
            vwap_at_entry=vwap if vwap is not None else 0.0,
            # Manual tags — preserve from original; never recompute
            execution_quality=trade.execution_quality,
            mistake_tag=trade.mistake_tag,
        )
        result.append(tagged)

    if _sqlite_date_hits:
        print(f"  [tag_engine] bars read from SQLite: {len(_sqlite_date_hits)} date/symbol pairs", flush=True)

    return result


# ---------------------------------------------------------------------------
# Bar loading
# ---------------------------------------------------------------------------


def _load_bars(trade_date: date, symbol: str, market_data_dir: Path) -> Optional[list]:
    """Load 1-min candles for a given date and symbol.

    Tries SQLite first; falls back to JSON file if not found in DB.
    Returns list of candle dicts with PST-naive ``ts`` key, or None if unavailable.
    """
    # --- Try SQLite first ---
    db_bars = _load_bars_from_db(trade_date, symbol)
    if db_bars is not None:
        return db_bars

    # --- Fall back to JSON ---
    return _load_bars_from_json(trade_date, symbol, market_data_dir)


_sqlite_date_hits: set = set()  # tracks (date, symbol) pairs read from SQLite


def _load_bars_from_db(trade_date: date, symbol: str) -> Optional[list]:
    """Load bars from SQLite. Returns list of candle dicts or None if not found."""
    try:
        from core_os.db.engine import SessionLocal
        from core_os.db.models import Bar
    except ImportError:
        return None

    session = SessionLocal()
    try:
        rows = (
            session.query(Bar)
            .filter(Bar.symbol == symbol, Bar.date == trade_date.isoformat())
            .order_by(Bar.timestamp)
            .all()
        )
        if not rows:
            return None
        _sqlite_date_hits.add((trade_date.isoformat(), symbol))

        result = []
        for row in rows:
            # epoch_ms for datetime field — same format as JSON candles
            epoch_ms = int((row.timestamp + timedelta(hours=8)).timestamp() * 1000)
            result.append({
                "open":     row.open,
                "high":     row.high,
                "low":      row.low,
                "close":    row.close,
                "volume":   row.volume,
                "ts":       row.timestamp,  # naive PST
                "datetime": epoch_ms,
            })
        return result
    except Exception as exc:
        logger.warning("DB bar load failed for %s %s: %s", symbol, trade_date, exc)
        return None
    finally:
        session.close()


def _load_bars_from_json(trade_date: date, symbol: str, market_data_dir: Path) -> Optional[list]:
    """Load 1-min candles from JSON file. Returns list of candle dicts or None."""
    path = market_data_dir / trade_date.isoformat() / f"{symbol}_1min.json"
    if not path.exists():
        return None

    try:
        with path.open("r") as fh:
            data = json.load(fh)
    except Exception as exc:
        logger.warning("Could not read bar file %s: %s", path, exc)
        return None

    if data.get("empty", False):
        return None

    raw_candles = data.get("candles", [])
    if not raw_candles:
        return None

    # Convert epoch-ms UTC → naive PST (UTC-8, no DST adjustment for simplicity)
    result = []
    for c in raw_candles:
        try:
            ts_pst = datetime.utcfromtimestamp(c["datetime"] / 1000) - timedelta(hours=8)
            result.append({
                "open":     float(c["open"]),
                "high":     float(c["high"]),
                "low":      float(c["low"]),
                "close":    float(c["close"]),
                "volume":   int(c.get("volume", 0)),
                "ts":       ts_pst,
                "datetime": c["datetime"],
            })
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("Skipping malformed candle: %s", exc)

    if not result:
        return None

    # Sort by timestamp ascending
    result.sort(key=lambda c: c["ts"])
    return result


# ---------------------------------------------------------------------------
# VWAP
# ---------------------------------------------------------------------------


def _compute_vwap(candles: Optional[list], up_to: datetime) -> Optional[float]:
    """Compute cumulative VWAP of all candles whose ts <= up_to."""
    if not candles:
        return None

    total_pv = 0.0
    total_vol = 0.0
    for c in candles:
        if c["ts"] > up_to:
            break
        typical = (c["high"] + c["low"] + c["close"]) / 3.0
        vol = float(c["volume"])
        total_pv += typical * vol
        total_vol += vol

    if total_vol == 0:
        return None
    return total_pv / total_vol


# ---------------------------------------------------------------------------
# ORB levels
# ---------------------------------------------------------------------------


def _orb_levels(candles: list) -> Optional[Tuple[float, float]]:
    """Return (orb_high, orb_low) from the first 5-min candle (06:30–06:34).

    Uses the highest high and lowest low across all candles in [06:30, 06:35).
    Returns None if no candles in that window.
    """
    orb_candles = [
        c for c in candles
        if c["ts"].hour == 6 and 30 <= c["ts"].minute < 35
    ]
    if not orb_candles:
        return None

    orb_high = max(c["high"] for c in orb_candles)
    orb_low  = min(c["low"]  for c in orb_candles)
    return orb_high, orb_low


# ---------------------------------------------------------------------------
# Helpers — candles before entry
# ---------------------------------------------------------------------------


def _candles_before_entry(candles: Optional[list], trade: Trade) -> list:
    """Return up to 10 candles whose ts < trade.open_timestamp."""
    if not candles or not trade.open_timestamp:
        return []
    before = [c for c in candles if c["ts"] < trade.open_timestamp]
    return before[-10:]


def _last_n_candles_before_entry(candles: Optional[list], trade: Trade, n: int) -> list:
    """Return up to n candles immediately before trade.open_timestamp."""
    if not candles or not trade.open_timestamp:
        return []
    before = [c for c in candles if c["ts"] < trade.open_timestamp]
    return before[-n:]


# ---------------------------------------------------------------------------
# Tag: auction_state
# ---------------------------------------------------------------------------


def _auction_state(ts: datetime) -> str:
    """Classify trade entry time into session window.

    - opening:  06:30–07:00 PST
    - mid_day:  07:00–12:30 PST
    - closing:  12:30–13:00 PST
    - "":       outside those windows
    """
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
# Tag: setup_tag
# ---------------------------------------------------------------------------


def _setup_tag(trade: Trade, candles: Optional[list]) -> str:
    """Classify trade setup. Returns "" if bars missing."""
    if candles is None:
        return ""

    entry_price = float(trade.avg_entry_price)
    entry_ts = trade.open_timestamp
    direction = trade.direction  # "LONG" or "SHORT"

    h = entry_ts.hour if entry_ts else 99
    m = entry_ts.minute if entry_ts else 0
    total_min = h * 60 + m

    # 1. ORB — entry within 06:30–07:00
    if 390 <= total_min < 420:
        orb = _orb_levels(candles)
        if orb:
            orb_high, orb_low = orb
            if direction == "LONG" and entry_price > orb_high:
                return "ORB"
            if direction == "SHORT" and entry_price < orb_low:
                return "ORB"

    # 2. ORB_trap — failed ORB breakout, entry in opposite direction
    orb = _orb_levels(candles)
    if orb and entry_ts:
        orb_high, orb_low = orb
        # Get candles after ORB window, before entry
        post_orb = [c for c in candles if c["ts"] >= _ts_at(entry_ts, 6, 35) and c["ts"] < entry_ts]
        # Check if ORB high was breached then reversed (failed bullish breakout → SHORT entry)
        if direction == "SHORT":
            breach_up = any(c["high"] > orb_high for c in post_orb)
            if breach_up:
                # Check if price returned below orb_high within 5 bars after breach
                breach_idx = next(
                    (i for i, c in enumerate(post_orb) if c["high"] > orb_high), None
                )
                if breach_idx is not None:
                    reversal_window = post_orb[breach_idx: breach_idx + 5]
                    if any(c["close"] < orb_high for c in reversal_window):
                        return "ORB_trap"

        if direction == "LONG":
            breach_dn = any(c["low"] < orb_low for c in post_orb)
            if breach_dn:
                breach_idx = next(
                    (i for i, c in enumerate(post_orb) if c["low"] < orb_low), None
                )
                if breach_idx is not None:
                    reversal_window = post_orb[breach_idx: breach_idx + 5]
                    if any(c["close"] > orb_low for c in reversal_window):
                        return "ORB_trap"

    # 3. VWAP_reclaim — entry after 07:00, crosses VWAP
    if total_min >= 420:
        vwap = _compute_vwap(candles, entry_ts)
        if vwap is not None:
            # Get candle immediately before entry
            prev = [c for c in candles if c["ts"] < entry_ts]
            if prev:
                prev_close = prev[-1]["close"]
                if direction == "LONG" and prev_close < vwap <= entry_price:
                    return "VWAP_reclaim"
                if direction == "SHORT" and prev_close > vwap >= entry_price:
                    return "VWAP_reclaim"

    # 4. momentum — 3 consecutive directional closes before entry
    recent = _last_n_candles_before_entry(candles, trade, 3)
    if len(recent) >= 3:
        closes = [c["close"] for c in recent]
        if direction == "LONG":
            if closes[0] < closes[1] < closes[2]:
                return "momentum"
        if direction == "SHORT":
            if closes[0] > closes[1] > closes[2]:
                return "momentum"

    # 5. countertrend — everything else
    return "countertrend"


def _ts_at(ref_ts: datetime, hour: int, minute: int) -> datetime:
    """Return a datetime on the same date as ref_ts at hour:minute."""
    return ref_ts.replace(hour=hour, minute=minute, second=0, microsecond=0)


# ---------------------------------------------------------------------------
# Tag: trade_allowed
# ---------------------------------------------------------------------------


def _trade_allowed(trade: Trade, session_trades: List[Trade]) -> str:
    """Check rule compliance. Returns "Y" if all rules pass, "N" if any fail."""
    # Rule 1: oversize guard
    if float(trade.max_abs_position) > 150:
        return "N"

    # Rule 2: chasing guard — no same-direction entry within 60 seconds
    #         after a prior losing trade in the same session
    if trade.open_timestamp:
        # Session trades sorted ascending by open_timestamp
        prior_losers = [
            t for t in session_trades
            if t.trade_id != trade.trade_id
            and t.open_timestamp is not None
            and t.open_timestamp < trade.open_timestamp
            and float(t.net_pnl) < 0
            and t.direction == trade.direction
        ]
        for loser in prior_losers:
            # Check if loser closed before this trade opened
            loser_close = loser.close_timestamp
            if loser_close is None:
                continue
            delta = (trade.open_timestamp - loser_close).total_seconds()
            if 0 <= delta <= 60:
                return "N"

    return "Y"


# ---------------------------------------------------------------------------
# Tag: location_tag
# ---------------------------------------------------------------------------


def _location_tag(trade: Trade, candles: Optional[list]) -> str:
    """Classify trade entry relative to key price levels."""
    if candles is None or not trade.open_timestamp:
        return ""

    entry_price = float(trade.avg_entry_price)
    entry_ts = trade.open_timestamp

    # Candles up to (but not including) entry bar
    bars_so_far = [c for c in candles if c["ts"] < entry_ts]

    vwap = _compute_vwap(candles, entry_ts)

    if not bars_so_far:
        if vwap is not None:
            return _location_by_vwap(entry_price, vwap)
        return "mid_range"

    session_high = max(c["high"] for c in bars_so_far)
    session_low  = min(c["low"]  for c in bars_so_far)

    # Derive prior session high/low: candles from the PREVIOUS day
    entry_date = entry_ts.date()
    prior_bars = [
        c for c in candles
        if c["ts"].date() < entry_date
    ]
    prior_high = max(c["high"] for c in prior_bars) if prior_bars else None
    prior_low  = min(c["low"]  for c in prior_bars) if prior_bars else None

    # 1. breakout — above prior session high or below prior session low,
    #    but only within 2% of the level. Entries far beyond the level
    #    (gap-up/gap-down day) fall through to intraday context tags.
    _BREAKOUT_TOL = 0.02
    if prior_high is not None and entry_price > prior_high:
        if (entry_price - prior_high) / prior_high <= _BREAKOUT_TOL:
            return "breakout"
    if prior_low is not None and entry_price < prior_low:
        if (prior_low - entry_price) / prior_low <= _BREAKOUT_TOL:
            return "breakout"

    # 2. extension_from_vwap — entry > 1.5% away from VWAP
    if vwap is not None and abs(entry_price - vwap) / vwap > 0.015:
        return "extension_from_vwap"

    # 3. range_high — within 0.1% of session high
    if session_high > 0 and abs(entry_price - session_high) / session_high <= 0.001:
        return "range_high"

    # 4. range_low — within 0.1% of session low
    if session_low > 0 and abs(entry_price - session_low) / session_low <= 0.001:
        return "range_low"

    # 5. vwap — within 0.15% of VWAP
    if vwap is not None and abs(entry_price - vwap) / vwap <= 0.0015:
        return "vwap"

    # 6. mid_range
    return "mid_range"


def _location_by_vwap(entry_price: float, vwap: float) -> str:
    """Minimal VWAP-based location when no prior bars exist."""
    if abs(entry_price - vwap) / vwap <= 0.0015:
        return "vwap"
    if abs(entry_price - vwap) / vwap > 0.015:
        return "extension_from_vwap"
    return "mid_range"


# ---------------------------------------------------------------------------
# Tag: market_state
# ---------------------------------------------------------------------------


def _market_state(candles_before_entry: list) -> str:
    """Classify market structure from up to 10 candles before entry."""
    bars = candles_before_entry[-10:]  # already sliced upstream, but be safe
    n = len(bars)

    if n < 3:
        return "unclear"

    # balance — range of all bars < 0.3% of midpoint
    all_highs = [c["high"] for c in bars]
    all_lows  = [c["low"]  for c in bars]
    total_range = max(all_highs) - min(all_lows)
    midpoint = (max(all_highs) + min(all_lows)) / 2.0
    if midpoint > 0 and total_range / midpoint < 0.003:
        return "balance"

    # compression — bar ranges strictly shrinking for 3+ consecutive bars
    ranges = [c["high"] - c["low"] for c in bars]
    if _has_consecutive_streak(ranges, direction="shrinking", min_len=3):
        return "compression"

    # expansion — bar ranges strictly growing for 3+ consecutive bars
    if _has_consecutive_streak(ranges, direction="growing", min_len=3):
        return "expansion"

    # trend — 7+ of 10 bars (or 70%+) directional
    threshold = max(7, int(n * 0.7 + 0.5)) if n >= 10 else max(1, round(n * 0.7))
    directional = _count_directional_bars(bars)
    if directional >= threshold:
        return "trend"

    return "unclear"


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


# ---------------------------------------------------------------------------
# Tag: acceptance_type
# ---------------------------------------------------------------------------


def _acceptance_type(trade: Trade, candles: Optional[list], location: str) -> str:
    """Classify price behavior at key level before entry.

    Algorithm (priority order):
    1. failed_breakout — close clearly crossed the level, then closed back through
       within 3 bars.
    2. acceptance — 2+ bars tested the level (high/low range overlaps level±tol).
    3. rejection — exactly 1 bar tested the level (wick touch), next bar does not.
    4. unclear — insufficient data or no clear pattern.
    """
    if candles is None or not trade.open_timestamp:
        return "unclear"

    entry_ts = trade.open_timestamp

    # Determine reference level from location_tag
    ref_level = _reference_level(trade, candles, location)
    if ref_level is None:
        return "unclear"

    # Get bars up to (not including) entry
    bars_before = [c for c in candles if c["ts"] < entry_ts]
    if len(bars_before) < 2:
        return "unclear"

    # Look at last 6 bars
    recent = bars_before[-6:]
    tol = ref_level * 0.002

    # 1. failed_breakout: close went clearly past level, then closed back through
    for i in range(len(recent) - 1):
        bar = recent[i]
        if bar["close"] > ref_level + tol:
            # closed above level — check if any of next 3 bars closes at/below level
            window = recent[i + 1: i + 4]
            if any(c["close"] <= ref_level + tol for c in window):
                return "failed_breakout"
        if bar["close"] < ref_level - tol:
            # closed below level — check if any of next 3 bars closes at/above level
            window = recent[i + 1: i + 4]
            if any(c["close"] >= ref_level - tol for c in window):
                return "failed_breakout"

    # A bar "tests" the level if its high/low range overlaps with level±tol
    def _tests_level(bar: dict) -> bool:
        return bar["low"] <= ref_level + tol and bar["high"] >= ref_level - tol

    test_bars = [b for b in recent if _tests_level(b)]

    # 2. acceptance — 2+ bars tested the level
    if len(test_bars) >= 2:
        return "acceptance"

    # 3. rejection — 1 bar tested the level; next bar did not
    if len(test_bars) == 1:
        idx = recent.index(test_bars[0])
        if idx < len(recent) - 1:
            next_bar = recent[idx + 1]
            if not _tests_level(next_bar):
                return "rejection"

    return "unclear"


def _reference_level(
    trade: Trade, candles: list, location: str
) -> Optional[float]:
    """Return the reference price level for acceptance_type computation."""
    entry_ts = trade.open_timestamp
    entry_price = float(trade.avg_entry_price)

    bars_before = [c for c in candles if c["ts"] < entry_ts] if entry_ts else []

    vwap = _compute_vwap(candles, entry_ts) if entry_ts else None

    if location == "range_high":
        if bars_before:
            return max(c["high"] for c in bars_before)
    elif location == "range_low":
        if bars_before:
            return min(c["low"] for c in bars_before)
    elif location == "vwap":
        return vwap
    elif location == "breakout":
        # Prior session high or low
        entry_date = entry_ts.date() if entry_ts else None
        if entry_date:
            prior = [c for c in candles if c["ts"].date() < entry_date]
            if prior:
                prior_high = max(c["high"] for c in prior)
                prior_low  = min(c["low"]  for c in prior)
                # Return whichever level is closer to entry
                if entry_price >= prior_high:
                    return prior_high
                if entry_price <= prior_low:
                    return prior_low
    elif location in ("extension_from_vwap", "mid_range"):
        return vwap

    return None


# ---------------------------------------------------------------------------
# Tag: setup_quality
# ---------------------------------------------------------------------------


def _setup_quality(
    location: str,
    market: str,
    acceptance: str,
    trade: Trade,
    vwap: Optional[float],
) -> int:
    """Compute setup quality score 0–6.

    One point for each criterion:
    1. Meaningful location (not mid_range)
    2. Clear structure (trend, compression, expansion)
    3. Clear acceptance/rejection
    4. Sufficient range potential (distance to VWAP >= 0.5%)
    5. Valid volatility (market not balance or unclear)
    6. VWAP alignment (vwap_condition not extended)
    """
    score = 0

    # 1. Meaningful location
    if location and location != "mid_range":
        score += 1

    # 2. Clear structure
    if market in ("trend", "compression", "expansion"):
        score += 1

    # 3. Clear acceptance/rejection
    if acceptance in ("acceptance", "rejection", "failed_breakout"):
        score += 1

    # 4. Range potential: distance from entry to VWAP >= 0.5%
    if vwap is not None and vwap > 0:
        entry = float(trade.avg_entry_price)
        dist = abs(entry - vwap) / vwap
        if dist >= 0.005:
            score += 1

    # 5. Valid volatility
    if market not in ("balance", "unclear"):
        score += 1

    # 6. VWAP alignment
    vc = _vwap_condition(float(trade.avg_entry_price), vwap)
    if vc not in ("extended_above", "extended_below"):
        score += 1

    return score


# ---------------------------------------------------------------------------
# Tag: vwap_condition
# ---------------------------------------------------------------------------


def _vwap_condition(entry_price: float, vwap: Optional[float]) -> str:
    """Classify price relative to VWAP."""
    if vwap is None or vwap == 0:
        return ""

    pct = (entry_price - vwap) / vwap  # signed

    if abs(pct) <= 0.001:
        return "at_vwap"
    if 0.001 < pct <= 0.005:
        return "above_vwap"
    if -0.005 <= pct < -0.001:
        return "below_vwap"
    if pct > 0.005:
        return "extended_above"
    # pct < -0.005
    return "extended_below"


# ---------------------------------------------------------------------------
# Tag: entry_type
# ---------------------------------------------------------------------------


def _entry_type(trade: Trade, candles: Optional[list]) -> str:
    """Classify entry as initiative, pullback, or ""."""
    if candles is None or not trade.open_timestamp:
        return ""

    direction = trade.direction
    entry_ts = trade.open_timestamp

    # Shortcut: breakout location → initiative
    location = _location_tag(trade, candles)
    if location == "breakout":
        return "initiative"

    recent = _last_n_candles_before_entry(candles, trade, 3)
    if len(recent) < 3:
        return ""

    closes = [c["close"] for c in recent]

    if direction == "LONG":
        if closes[0] < closes[1] < closes[2]:
            return "initiative"
        # At least 1 bar moved against trade direction (retracement bar)
        for i in range(1, 3):
            if closes[i] < closes[i - 1]:
                return "pullback"
    elif direction == "SHORT":
        if closes[0] > closes[1] > closes[2]:
            return "initiative"
        for i in range(1, 3):
            if closes[i] > closes[i - 1]:
                return "pullback"

    return ""


# ---------------------------------------------------------------------------
# Tag: decision_quality
# ---------------------------------------------------------------------------


def _decision_quality(
    sq: int,
    allowed: str,
    location: str,
    acceptance: str,
) -> str:
    """Composite classification from sub-criteria.

    low_quality conditions checked first (any one triggers it).
    """
    # low_quality: any single condition triggers
    if sq <= 2 or allowed == "N" or location == "mid_range" or acceptance == "unclear":
        return "low_quality"

    # high_quality: all conditions required
    if sq >= 5 and allowed == "Y" and location != "mid_range" and acceptance != "unclear":
        return "high_quality"

    # medium_quality: fallback for sq in (3, 4)
    return "medium_quality"


# ---------------------------------------------------------------------------
# Tag: MAE / MFE
# ---------------------------------------------------------------------------


def _mae_mfe(
    trade: Trade, candles: Optional[list]
) -> Tuple[float, float]:
    """Compute Maximum Adverse and Favorable Excursion in dollars."""
    if candles is None or not trade.open_timestamp or not trade.close_timestamp:
        return 0.0, 0.0

    open_ts  = trade.open_timestamp
    close_ts = trade.close_timestamp
    entry    = float(trade.avg_entry_price)
    qty      = float(trade.total_quantity)

    # Candles during holding period: ts in [open_ts, close_ts]
    holding_bars = [
        c for c in candles
        if open_ts <= c["ts"] <= close_ts
    ]

    if not holding_bars:
        return 0.0, 0.0

    lows  = [c["low"]  for c in holding_bars]
    highs = [c["high"] for c in holding_bars]

    if trade.direction == "LONG":
        mae = (entry - min(lows))  * qty
        mfe = (max(highs) - entry) * qty
    else:  # SHORT
        mae = (max(highs) - entry) * qty
        mfe = (entry - min(lows))  * qty

    return round(max(0.0, mae), 2), round(max(0.0, mfe), 2)
