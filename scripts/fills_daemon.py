#!/usr/bin/env python3
"""Intraday fills daemon (Phase A9).

Polls the Schwab transactions endpoint every 60 seconds during market hours
(6:25–13:05 Pacific) and persists new fills to the `intraday_fills` table in
data/bars.db. Fills are available for A10 MCP queries without touching
journal.xlsx during the trading session.

The existing daily pipeline (schwab_fetch_fills.py → run_daily_update.py)
continues to write canonical fills into the Excel journal at end of day.

Kill switch: touch config/STOP_TRADING to abort.

Usage:
    python scripts/fills_daemon.py
    python scripts/fills_daemon.py --dry-run
    python scripts/fills_daemon.py --once   (single poll cycle, then exit)
"""

import argparse
import json
import os
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from dotenv import load_dotenv

load_dotenv()

import jsonschema
import requests
from sqlalchemy.exc import IntegrityError

from adapters.broker.schwab.api_client import ApiError, SchwabApiClient
from adapters.broker.schwab.oauth_client import OAuthError, SchwabOAuthClient
from adapters.broker.schwab.transaction_mapper import (
    MappingError,
    map_schwab_transaction_to_fill,
)
from core_os.audit.audit_log import AuditLogger
from core_os.db.engine import SessionLocal
from core_os.db.models import IntradayFill
from core_os.safety.kill_switch import is_kill_switch_active

TZ = ZoneInfo("America/Los_Angeles")
MARKET_OPEN  = (6, 25)   # hour, minute Pacific
MARKET_CLOSE = (13, 5)   # hour, minute Pacific
POLL_INTERVAL = 60        # seconds

SCHEMA_PATH    = _PROJECT_ROOT / "schemas" / "schwab_transactions.json"
SNAPSHOT_BASE  = _PROJECT_ROOT / "artifacts" / "intraday_fills"

_SCHEMA: dict | None = None


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[fills_daemon] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)


def _load_schema() -> dict:
    global _SCHEMA
    if _SCHEMA is None:
        _SCHEMA = json.loads(SCHEMA_PATH.read_text())
    return _SCHEMA


def _validate_transactions(raw: list) -> None:
    """Validate raw Schwab transaction list against JSON schema. Raises jsonschema.ValidationError."""
    jsonschema.validate(instance=raw, schema=_load_schema())


def _save_snapshot(raw: list, fetch_ts: datetime) -> Path:
    """Save raw API response to artifacts/intraday_fills/YYYY-MM-DD/HHMMSS_raw.json."""
    date_str = fetch_ts.strftime("%Y-%m-%d")
    time_str = fetch_ts.strftime("%H%M%S")
    out_dir = SNAPSHOT_BASE / date_str
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{time_str}_raw.json"
    out_path.write_text(json.dumps(raw, indent=2))
    return out_path


def _upsert_fills(fills, today: date, fetched_at: datetime, dry_run: bool = False) -> tuple[int, int]:
    """Upsert Fill objects into intraday_fills. Returns (added, skipped)."""
    if dry_run:
        return len(fills), 0

    added = 0
    skipped = 0
    session = SessionLocal()
    try:
        for fill in fills:
            row = IntradayFill(
                date=today.isoformat(),
                external_trade_id=fill.external_trade_id,
                timestamp=fill.timestamp,
                symbol=fill.symbol,
                side=fill.side,
                quantity=int(fill.quantity),
                price=float(fill.price),
                account=fill.account or None,
                fetched_at=fetched_at,
            )
            try:
                with session.begin_nested():
                    session.add(row)
                added += 1
            except IntegrityError:
                skipped += 1
        session.commit()
    finally:
        session.close()
    return added, skipped


def _poll(
    api: SchwabApiClient,
    account_hash: str,
    today: date,
    account: str,
    audit: AuditLogger,
    dry_run: bool = False,
) -> None:
    """Single poll cycle: fetch → snapshot → validate → map → upsert → audit."""
    fetch_ts = datetime.now(timezone.utc)

    try:
        raw = api.get_transactions(
            account_hash=account_hash,
            start_date=today,
            end_date=today,
            types="TRADE",
        )
    except requests.exceptions.ReadTimeout:
        _log("Schwab API read timeout — skipping poll cycle", error=True)
        audit.log("intraday_fill_poll_error", {"error": "ReadTimeout"})
        return
    except requests.exceptions.RequestException as exc:
        _log(f"Network error fetching transactions: {exc}", error=True)
        audit.log("intraday_fill_poll_error", {"error": str(exc)})
        return
    except ApiError as exc:
        _log(f"API error fetching transactions: {exc}", error=True)
        audit.log("intraday_fill_poll_error", {"error": str(exc)})
        return

    # Save input snapshot before any transformation (A-track invariant)
    snapshot_path = _save_snapshot(raw, fetch_ts)
    _log(f"Fetched {len(raw)} transaction(s); snapshot → {snapshot_path.name}")

    # Schema gate — validate before accessing any field
    try:
        _validate_transactions(raw)
    except jsonschema.ValidationError as exc:
        _log(f"Schema validation failed — skipping poll cycle: {exc.message}", error=True)
        audit.log("intraday_fill_schema_error", {
            "snapshot": str(snapshot_path),
            "error": exc.message,
        })
        return

    # Map to Fill domain objects
    fills = []
    mapping_errors = []
    for txn in raw:
        try:
            fill = map_schwab_transaction_to_fill(txn, account=account)
            if fill is not None:
                fills.append(fill)
        except MappingError as exc:
            mapping_errors.append(str(exc))

    for err in mapping_errors:
        _log(f"Mapping warning: {err}")

    if dry_run:
        _log(f"Dry run — {len(fills)} fill(s) mapped (not written):")
        for f in fills:
            _log(f"  {f.external_trade_id}  {f.timestamp}  {f.symbol} {f.side} {f.quantity}sh @ {f.price}")
        return

    # Upsert into intraday_fills
    added, skipped = _upsert_fills(fills, today, fetch_ts, dry_run=False)

    audit.log("intraday_fill_upsert", {
        "date": today.isoformat(),
        "snapshot": str(snapshot_path),
        "transactions_fetched": len(raw),
        "fills_mapped": len(fills),
        "added": added,
        "skipped": skipped,
        "mapping_errors": len(mapping_errors),
    })
    _log(f"Poll complete: {added} new fill(s), {skipped} duplicate(s) skipped")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Intraday fills daemon — polls Schwab every 60s during market hours."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print fills without writing to database",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single poll cycle then exit (useful for testing)",
    )
    return parser


def main() -> None:
    args = _build_parser().parse_args()

    # Kill switch — check at entry
    if is_kill_switch_active():
        _log("Kill switch active (config/STOP_TRADING) — exiting immediately")
        sys.exit(0)

    _log("fills_daemon starting" + (" [DRY RUN]" if args.dry_run else ""))

    try:
        oauth = SchwabOAuthClient.from_env()
    except OAuthError as exc:
        _log(f"OAuth error: {exc}", error=True)
        sys.exit(1)

    api = SchwabApiClient(oauth)

    try:
        account_hash = api.get_account_hash()
    except ApiError as exc:
        _log(f"Error getting account hash: {exc}", error=True)
        sys.exit(1)

    account = os.getenv("SCHWAB_ACCOUNT_NUMBER", "")
    today = date.today()
    audit = AuditLogger(domain="trading", run_date=today.isoformat())
    audit.log("fills_daemon_start", {"date": today.isoformat(), "dry_run": args.dry_run})

    _log(f"Market hours: {MARKET_OPEN[0]:02d}:{MARKET_OPEN[1]:02d}–{MARKET_CLOSE[0]:02d}:{MARKET_CLOSE[1]:02d} Pacific  |  poll interval: {POLL_INTERVAL}s")

    while True:
        if is_kill_switch_active():
            _log("Kill switch activated — exiting")
            audit.log("fills_daemon_kill_switch")
            break

        now_pacific = datetime.now(TZ)
        now_hm = (now_pacific.hour, now_pacific.minute)

        if now_hm >= MARKET_CLOSE:
            _log("Market closed — exiting")
            audit.log("fills_daemon_market_close", {"time": now_pacific.isoformat()})
            break

        if now_hm >= MARKET_OPEN:
            _poll(api, account_hash, today, account, audit, dry_run=args.dry_run)
        else:
            _log(f"Pre-market — waiting until {MARKET_OPEN[0]:02d}:{MARKET_OPEN[1]:02d} Pacific")

        if args.once:
            _log("--once flag set — exiting after single cycle")
            break

        time.sleep(POLL_INTERVAL)

    _log("fills_daemon exiting")


if __name__ == "__main__":
    main()
