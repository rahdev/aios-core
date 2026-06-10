#!/usr/bin/env python3
"""AI Trade Plan Generation — WF32.

Reads key price levels and market state signals from bars.db, calls the Claude
Haiku API to generate a structured trade plan, validates against
schemas/trade_plan.json, stores in the trade_plans table, and sends a Telegram
message.

Two modes:
  eod       — runs at 1:10 PM PT (after compute_levels EOD at 1:05 PM PT)
  premarket — runs at 6:20 AM PT (after compute_levels premarket at 6:15 AM PT)

Fail-closed:
  - No levels in DB → log warning, exit cleanly
  - Claude API error → log error, exit cleanly, no Telegram
  - Schema validation failure → log error, exit cleanly, no Telegram
  - Kill switch active → abort immediately

Usage:
    python scripts/generate_trade_plan.py --mode eod [--symbol TSLA] [--dry-run]
    python scripts/generate_trade_plan.py --mode premarket [--symbol TSLA] [--dry-run]
"""

import argparse
import json
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from dotenv import load_dotenv

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import requests
import jsonschema
from core_os.db.engine import SessionLocal, engine
from core_os.db.models import Base, Level, MarketStateSignal, TradePlan
from core_os.safety.kill_switch import is_kill_switch_active
from sqlalchemy import text

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

REPO = Path(__file__).resolve().parent.parent
SCHEMA_PATH = REPO / "schemas" / "trade_plan.json"

CLAUDE_MODEL = "claude-haiku-4-5-20251001"
CLAUDE_MAX_TOKENS = 1500
CLAUDE_API_URL = "https://api.anthropic.com/v1/messages"

SYSTEM_PROMPT = """You are a professional intraday trader assistant. Generate a structured trade plan in JSON format.

Trading Rules (NON-NEGOTIABLE):
- Maximum 3 trades per day
- Maximum $250 daily loss limit
- Entry types are ONLY "Fade" or "Pullback" — NEVER use "Responsive"
  * Fade = entering AGAINST a move INTO a level (e.g., price runs into PDH, fade the move short)
  * Pullback = trend continuation AFTER a level BREAK and RETEST
- Only trade at edges/levels with clear structure
- Never trade chop or congestion zones
- Trap and breakout setups only (no chasing)
- Setup types: trap, breakout, rejection

Output ONLY valid JSON with EXACTLY these fields (no extras, no nesting differences):
{
  "market_state": "<one sentence classification>",
  "market_state_detail": "<2-3 sentences: what happened, what to expect>",
  "prior_week_context_shift": "<how today differs from last week>",
  "setups": [
    {
      "rank": "PRIMARY",
      "zone_low": <float>,
      "zone_high": <float>,
      "level_type": "<string>",
      "direction": "LONG or SHORT",
      "setup_type": "trap or breakout or rejection",  (NEVER use Fade/Pullback here — setup_type describes the PATTERN)
      "entry_type": "Fade or Pullback",  (NEVER use trap/breakout/rejection here — entry_type describes HOW you enter)
      "entry_trigger": "<specific price action condition>",
      "stop": <float>,
      "target_1": <float>,
      "target_2": <float>,
      "notes": "<optional string>"
    }
  ],
  "no_trade_zone_low": <float or null>,
  "no_trade_zone_high": <float or null>,
  "no_trade_reason": "<string or null>",
  "opening_scenarios": {
    "open_high": "<string>",
    "open_low": "<string>",
    "gap_scenario": "<string>"
  },
  "key_shift": "<what changed from prior plan>"
}

No prose, no markdown, no code blocks. Raw JSON only."""

# Dry-run fixture for testing without API/DB
DRY_RUN_FIXTURE = {
    "levels": [
        {"level_type": "PDH", "zone_low": 388.42, "zone_high": 389.58,
         "significance_score": 4.5, "setup_types": '["trap","breakout"]',
         "is_tradeable": True, "premarket_status": None},
        {"level_type": "PDL", "zone_low": 375.30, "zone_high": 376.20,
         "significance_score": 3.8, "setup_types": '["trap"]',
         "is_tradeable": True, "premarket_status": None},
        {"level_type": "round_number", "zone_low": 400.00, "zone_high": 401.00,
         "significance_score": 2.0, "setup_types": '["breakout"]',
         "is_tradeable": True, "premarket_status": None},
    ],
    "market_state_signals": {
        "atr_expansion_ratio": 1.2,
        "vwap_distance_pct": -0.3,
        "above_below_vwap": "BELOW",
        "prior_day_range_pct": 2.1,
        "prior_week_high": 405.00,
        "prior_week_low": 372.50,
        "prior_week_avg_range_pct": 1.8,
        "premarket_flush_level": None,
        "premarket_reclaim_level": None,
        "premarket_direction": None,
        "premarket_trap_detected": None,
    },
}

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[generate_trade_plan] {ts} {msg}"
    print(line, file=sys.stderr if error else sys.stdout, flush=True)


# ---------------------------------------------------------------------------
# Date helpers
# ---------------------------------------------------------------------------


def _next_trading_date(d: date) -> date:
    """Return the next weekday (Mon–Fri) after d. Skips weekends only."""
    next_d = d + timedelta(days=1)
    while next_d.weekday() >= 5:
        next_d += timedelta(days=1)
    return next_d


# ---------------------------------------------------------------------------
# Schema validation
# ---------------------------------------------------------------------------


def _load_schema() -> dict:
    with open(SCHEMA_PATH) as f:
        return json.load(f)


def _validate_trade_plan(plan: dict, schema: dict) -> bool:
    """Return True if plan passes schema validation, False otherwise."""
    try:
        jsonschema.validate(instance=plan, schema=schema)
        return True
    except jsonschema.ValidationError as e:
        _log(f"Schema validation failed: {e.message}", error=True)
        return False


# ---------------------------------------------------------------------------
# DB reads
# ---------------------------------------------------------------------------


def _read_levels(symbol: str, trade_date: str) -> list[dict]:
    """Read tradeable levels for the given symbol and trading date."""
    with SessionLocal() as session:
        rows = session.execute(
            text(
                "SELECT level_type, zone_low, zone_high, significance_score, "
                "setup_types, is_tradeable, premarket_status "
                "FROM levels "
                "WHERE symbol = :sym AND date = :dt AND is_tradeable = 1 "
                "ORDER BY significance_score DESC"
            ),
            {"sym": symbol, "dt": trade_date},
        ).fetchall()
    return [
        {
            "level_type": r[0],
            "zone_low": r[1],
            "zone_high": r[2],
            "significance_score": r[3],
            "setup_types": r[4],
            "is_tradeable": bool(r[5]),
            "premarket_status": r[6],
        }
        for r in rows
    ]


def _read_market_state_signals(symbol: str, trade_date: str, mode: str) -> dict | None:
    """Read market state signals for the given symbol, date, and mode."""
    with SessionLocal() as session:
        row = session.execute(
            text(
                "SELECT atr_expansion_ratio, vwap_distance_pct, above_below_vwap, "
                "prior_day_range_pct, prior_week_high, prior_week_low, "
                "prior_week_avg_range_pct, premarket_flush_level, "
                "premarket_reclaim_level, premarket_direction, premarket_trap_detected "
                "FROM market_state_signals "
                "WHERE symbol = :sym AND date = :dt AND mode = :mode "
                "ORDER BY id DESC LIMIT 1"
            ),
            {"sym": symbol, "dt": trade_date, "mode": mode},
        ).fetchone()
    if row is None:
        return None
    return {
        "atr_expansion_ratio": row[0],
        "vwap_distance_pct": row[1],
        "above_below_vwap": row[2],
        "prior_day_range_pct": row[3],
        "prior_week_high": row[4],
        "prior_week_low": row[5],
        "prior_week_avg_range_pct": row[6],
        "premarket_flush_level": row[7],
        "premarket_reclaim_level": row[8],
        "premarket_direction": row[9],
        "premarket_trap_detected": bool(row[10]) if row[10] is not None else None,
    }


# ---------------------------------------------------------------------------
# Prompt construction
# ---------------------------------------------------------------------------


def _build_user_prompt(symbol: str, trade_date: str, mode: str,
                        levels: list[dict], signals: dict) -> str:
    """Build the user-facing prompt for Claude."""
    # Parse setup_types JSON strings for readability
    levels_clean = []
    for lvl in levels:
        st = lvl.get("setup_types")
        if st and isinstance(st, str):
            try:
                st = json.loads(st)
            except (json.JSONDecodeError, ValueError):
                pass
        levels_clean.append({
            "level_type": lvl["level_type"],
            "zone_low": lvl["zone_low"],
            "zone_high": lvl["zone_high"],
            "significance_score": lvl["significance_score"],
            "setup_types": st,
            "premarket_status": lvl.get("premarket_status"),
        })

    context = {
        "symbol": symbol,
        "trading_date": trade_date,
        "mode": mode,
        "market_state_signals": signals,
        "price_levels": levels_clean,
    }

    return (
        f"Generate a trade plan for {symbol} on {trade_date} (mode={mode}).\n\n"
        f"Market context:\n{json.dumps(context, indent=2)}\n\n"
        "Return ONLY valid JSON matching the trade_plan schema. "
        "Use entry_type 'Fade' (entering against a move into a level) "
        "or 'Pullback' (trend continuation after break/retest). "
        "Never use 'Responsive'. "
        "Include 1-3 setups ranked PRIMARY/SECONDARY/TERTIARY. "
        "Set no_trade_zone_low/high/reason if there is a congestion zone to avoid. "
        "Set key_shift to describe what changed from prior plan (especially for premarket mode)."
    )


# ---------------------------------------------------------------------------
# Claude API call
# ---------------------------------------------------------------------------


def _call_claude_api(api_key: str, system_prompt: str, user_prompt: str) -> str:
    """Call Claude Haiku API and return the raw text response.

    Uses prompt caching (cache_control) on the system prompt to reduce cost
    on repeated daily runs.
    """
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "anthropic-beta": "prompt-caching-2024-07-31",
        "content-type": "application/json",
    }
    payload = {
        "model": CLAUDE_MODEL,
        "max_tokens": CLAUDE_MAX_TOKENS,
        "temperature": 0,
        "system": [
            {
                "type": "text",
                "text": system_prompt,
                "cache_control": {"type": "ephemeral"},
            }
        ],
        "messages": [
            {"role": "user", "content": user_prompt},
        ],
    }
    resp = requests.post(CLAUDE_API_URL, headers=headers, json=payload, timeout=60)
    if not resp.ok:
        raise RuntimeError(
            f"Claude API error {resp.status_code}: {resp.text[:500]}"
        )
    data = resp.json()
    return data["content"][0]["text"]


def _parse_claude_response(raw: str) -> dict:
    """Parse the raw Claude response text as JSON.

    Strips markdown code fences if present.
    """
    body = raw.strip()
    if body.startswith("```"):
        # Strip opening fence (```json or ```)
        body = body.split("\n", 1)[1] if "\n" in body else body[3:]
        # Strip closing fence
        if body.endswith("```"):
            body = body[:-3]
        body = body.strip()
    return json.loads(body)


# ---------------------------------------------------------------------------
# DB write
# ---------------------------------------------------------------------------


def _upsert_trade_plan(
    trade_date: str,
    symbol: str,
    mode: str,
    plan: dict,
    raw_response: str,
) -> None:
    """Delete existing row (if any) and insert new TradePlan record."""
    with SessionLocal() as session:
        session.execute(
            text(
                "DELETE FROM trade_plans "
                "WHERE symbol = :sym AND date = :dt AND mode = :mode"
            ),
            {"sym": symbol, "dt": trade_date, "mode": mode},
        )
        row = TradePlan(
            date=trade_date,
            symbol=symbol,
            mode=mode,
            market_state=plan["market_state"],
            market_state_detail=plan["market_state_detail"],
            prior_week_context_shift=plan["prior_week_context_shift"],
            setups_json=json.dumps(plan["setups"]),
            opening_scenarios_json=json.dumps(plan["opening_scenarios"]),
            no_trade_zone_low=plan.get("no_trade_zone_low"),
            no_trade_zone_high=plan.get("no_trade_zone_high"),
            no_trade_reason=plan.get("no_trade_reason"),
            key_shift=plan.get("key_shift"),
            raw_claude_response=raw_response,
            created_at=datetime.utcnow(),
        )
        session.add(row)
        session.commit()


# ---------------------------------------------------------------------------
# Telegram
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
            _log(f"Telegram error {resp.status_code}: {resp.text[:200]}", error=True)
    except Exception as e:
        _log(f"Telegram send failed: {e}", error=True)


def _format_eod_telegram(symbol: str, trade_date: str, plan: dict) -> str:
    """Format EOD trade plan as Telegram message."""
    lines = [
        f"📊 {symbol} Trade Plan — {trade_date}",
        "",
        f"Market: {plan['market_state']}",
        plan["market_state_detail"],
        "",
        f"Context shift: {plan['prior_week_context_shift']}",
        "",
        "── Setups ──────────────────────────",
    ]
    for setup in plan["setups"]:
        rank = setup["rank"]
        direction = setup["direction"]
        entry_type = setup["entry_type"]
        zone = f"${setup['zone_low']:.2f}–${setup['zone_high']:.2f}"
        lines.append(
            f"{rank} — {direction} {entry_type} @ {zone}"
        )
        lines.append(f"  Trigger: {setup['entry_trigger']}")
        lines.append(
            f"  Stop: ${setup['stop']:.2f}  "
            f"Target: ${setup['target_1']:.2f} / ${setup['target_2']:.2f}"
        )
        if setup.get("notes"):
            lines.append(f"  Note: {setup['notes']}")
        lines.append("")

    ntl = plan.get("no_trade_zone_low")
    nth = plan.get("no_trade_zone_high")
    ntr = plan.get("no_trade_reason")
    if ntl is not None and nth is not None:
        lines.append(f"🚫 No-trade: ${ntl:.2f}–${nth:.2f}")
        if ntr:
            lines.append(f"   {ntr}")
        lines.append("")

    scen = plan.get("opening_scenarios", {})
    lines += [
        "── Opening Scenarios ───────────────",
        f"▲ Open high: {scen.get('open_high', 'N/A')}",
        f"▼ Open low:  {scen.get('open_low', 'N/A')}",
        f"⚡ Gap:       {scen.get('gap_scenario', 'N/A')}",
    ]
    return "\n".join(lines)


def _format_premarket_telegram(symbol: str, trade_date: str, plan: dict) -> str:
    """Format premarket update as Telegram message."""
    lines = [
        f"🌅 {symbol} Premarket Update — {trade_date}",
        "",
    ]
    key_shift = plan.get("key_shift")
    if key_shift:
        lines += [f"Key shift: {key_shift}", ""]

    # Show all setups (primary focus in premarket)
    for setup in plan["setups"]:
        rank = setup["rank"]
        direction = setup["direction"]
        entry_type = setup["entry_type"]
        zone = f"${setup['zone_low']:.2f}–${setup['zone_high']:.2f}"
        lines.append(f"{rank} — {direction} {entry_type} @ {zone}")
        lines.append(f"  Trigger: {setup['entry_trigger']}")
        lines.append(
            f"  Stop: ${setup['stop']:.2f}  "
            f"Target: ${setup['target_1']:.2f} / ${setup['target_2']:.2f}"
        )
        if setup.get("notes"):
            lines.append(f"  Note: {setup['notes']}")
        lines.append("")

    # Premarket trap info
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Core runners
# ---------------------------------------------------------------------------


def run_eod(
    symbol: str,
    trade_date: str,
    api_key: str,
    bot_token: str,
    chat_id: str,
    dry_run: bool = False,
) -> None:
    """Generate EOD trade plan and send Telegram."""
    if dry_run:
        levels = DRY_RUN_FIXTURE["levels"]
        signals = DRY_RUN_FIXTURE["market_state_signals"]
    else:
        levels = _read_levels(symbol, trade_date)
        if not levels:
            _log(f"No tradeable levels in DB for {symbol} {trade_date} — skipping.", error=True)
            return
        signals = _read_market_state_signals(symbol, trade_date, "eod")
        if signals is None:
            _log(
                f"No market_state_signals for {symbol} {trade_date} mode=eod — skipping.",
                error=True,
            )
            return

    user_prompt = _build_user_prompt(symbol, trade_date, "eod", levels, signals)

    if dry_run:
        _log("[DRY-RUN] System prompt:")
        print(SYSTEM_PROMPT)
        _log("[DRY-RUN] User prompt:")
        print(user_prompt)
        # Use a fixture response for dry-run
        plan = _get_dry_run_plan(trade_date)
        schema = _load_schema()
        if not _validate_trade_plan(plan, schema):
            _log("[DRY-RUN] Fixture plan failed schema validation.", error=True)
            return
        msg = _format_eod_telegram(symbol, trade_date, plan)
        _log("[DRY-RUN] Telegram message:")
        print(msg)
        return

    schema = _load_schema()
    try:
        raw = _call_claude_api(api_key, SYSTEM_PROMPT, user_prompt)
    except Exception as e:
        _log(f"Claude API call failed: {e}", error=True)
        return
    _log(f"Claude response received ({len(raw)} chars)")

    try:
        plan = _parse_claude_response(raw)
    except (json.JSONDecodeError, ValueError) as e:
        _log(f"Failed to parse Claude response as JSON: {e}", error=True)
        return

    if not _validate_trade_plan(plan, schema):
        return

    _upsert_trade_plan(trade_date, symbol, "eod", plan, raw)
    _log(f"Trade plan written to DB for {symbol} {trade_date} mode=eod")

    msg = _format_eod_telegram(symbol, trade_date, plan)
    _send_telegram(msg, bot_token, chat_id)
    _log("EOD trade plan Telegram sent.")


def run_premarket(
    symbol: str,
    trade_date: str,
    api_key: str,
    bot_token: str,
    chat_id: str,
    dry_run: bool = False,
) -> None:
    """Generate premarket trade plan update and send Telegram."""
    if dry_run:
        levels = DRY_RUN_FIXTURE["levels"]
        signals = DRY_RUN_FIXTURE["market_state_signals"]
    else:
        levels = _read_levels(symbol, trade_date)
        if not levels:
            _log(
                f"No tradeable levels in DB for {symbol} {trade_date} — skipping.",
                error=True,
            )
            return
        signals = _read_market_state_signals(symbol, trade_date, "premarket")
        if signals is None:
            # Fall back to eod signals if premarket not yet available
            signals = _read_market_state_signals(symbol, trade_date, "eod")
        if signals is None:
            _log(
                f"No market_state_signals for {symbol} {trade_date} — skipping.",
                error=True,
            )
            return

    user_prompt = _build_user_prompt(symbol, trade_date, "premarket", levels, signals)

    if dry_run:
        _log("[DRY-RUN] User prompt (premarket):")
        print(user_prompt)
        plan = _get_dry_run_plan(trade_date)
        schema = _load_schema()
        if not _validate_trade_plan(plan, schema):
            _log("[DRY-RUN] Fixture plan failed schema validation.", error=True)
            return
        msg = _format_premarket_telegram(symbol, trade_date, plan)
        _log("[DRY-RUN] Premarket Telegram message:")
        print(msg)
        return

    schema = _load_schema()
    try:
        raw = _call_claude_api(api_key, SYSTEM_PROMPT, user_prompt)
    except Exception as e:
        _log(f"Claude API call failed: {e}", error=True)
        return
    _log(f"Claude response received ({len(raw)} chars)")

    try:
        plan = _parse_claude_response(raw)
    except (json.JSONDecodeError, ValueError) as e:
        _log(f"Failed to parse Claude response as JSON: {e}", error=True)
        return

    if not _validate_trade_plan(plan, schema):
        return

    _upsert_trade_plan(trade_date, symbol, "premarket", plan, raw)
    _log(f"Trade plan written to DB for {symbol} {trade_date} mode=premarket")

    msg = _format_premarket_telegram(symbol, trade_date, plan)
    _send_telegram(msg, bot_token, chat_id)
    _log("Premarket trade plan Telegram sent.")


def _get_dry_run_plan(trade_date: str) -> dict:
    """Return a fixture trade plan for dry-run testing."""
    return {
        "market_state": "Range-bound with bearish bias below VWAP",
        "market_state_detail": (
            "TSLA closed below VWAP with compressed ATR. "
            "PDH at $389 acted as resistance. "
            "Expect opening volatility with possible trap at PDH before continuation lower."
        ),
        "prior_week_context_shift": (
            "Last week averaged 1.8% range; today's range compressed to 1.2%. "
            "Weekly high $405 is the key overhead level."
        ),
        "setups": [
            {
                "rank": "PRIMARY",
                "zone_low": 388.42,
                "zone_high": 389.58,
                "level_type": "PDH",
                "direction": "SHORT",
                "setup_type": "trap",
                "entry_type": "Fade",
                "entry_trigger": "Price reclaims PDH zone intraday, fails to hold — fade short on rejection candle",
                "stop": 390.50,
                "target_1": 384.00,
                "target_2": 380.00,
                "notes": "High-probability fade if open drives into PDH and stalls",
            },
            {
                "rank": "SECONDARY",
                "zone_low": 375.30,
                "zone_high": 376.20,
                "level_type": "PDL",
                "direction": "LONG",
                "setup_type": "trap",
                "entry_type": "Fade",
                "entry_trigger": "Flush into PDL zone with reclaim above 376.20 on 1-min close",
                "stop": 374.00,
                "target_1": 381.00,
                "target_2": 385.00,
            },
        ],
        "no_trade_zone_low": 382.00,
        "no_trade_zone_high": 387.00,
        "no_trade_reason": "VWAP congestion zone — multiple failed breakouts; no edge in this range",
        "opening_scenarios": {
            "open_high": "Gap up into PDH $388–390 → fade short, target $384",
            "open_low": "Gap down below PDL $375 → wait for reclaim, fade long from $376",
            "gap_scenario": "Neutral open near $382 → no-trade zone until clear break of PDH or PDL",
        },
        "key_shift": None,
    }


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    load_dotenv(REPO / ".env")

    if is_kill_switch_active():
        _log("KILL SWITCH ACTIVE — aborting.", error=True)
        sys.exit(1)

    parser = argparse.ArgumentParser(description="WF32 — AI Trade Plan Generation")
    parser.add_argument(
        "--mode",
        choices=["eod", "premarket"],
        required=True,
        help="Run mode: eod (1:10 PM PT) or premarket (6:20 AM PT)",
    )
    parser.add_argument(
        "--symbol",
        default="TSLA",
        help="Ticker symbol (default: TSLA)",
    )
    parser.add_argument(
        "--date",
        default=None,
        help="Override trading date as YYYY-MM-DD (default: today)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print prompt and plan to stdout; no API call, DB write, or Telegram",
    )
    args = parser.parse_args()

    # EOD levels are persisted under the NEXT trading date (see compute_levels.py).
    # When the EOD job fires at 1:10 PM PT, today's date has no levels yet —
    # they were written under tomorrow's date 5 minutes earlier by levels_eod.
    # Premarket levels are stored under today's date (written the prior EOD run).
    if args.date:
        trade_date = args.date
    elif args.mode == "eod":
        trade_date = _next_trading_date(date.today()).isoformat()
    else:
        trade_date = date.today().isoformat()
    symbol = args.symbol.upper()

    if not args.dry_run:
        Base.metadata.create_all(engine)

    api_key = os.getenv("TRADE_PLAN_API_KEY", "")
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "")

    if not args.dry_run and not api_key:
        _log("TRADE_PLAN_API_KEY not set — aborting.", error=True)
        sys.exit(1)

    try:
        if args.mode == "eod":
            run_eod(symbol, trade_date, api_key, bot_token, chat_id, dry_run=args.dry_run)
        else:
            run_premarket(symbol, trade_date, api_key, bot_token, chat_id, dry_run=args.dry_run)
    except Exception as e:
        _log(f"ERROR: {e}", error=True)
        sys.exit(0)  # exit 0 so launchd doesn't retry-loop


if __name__ == "__main__":
    main()
