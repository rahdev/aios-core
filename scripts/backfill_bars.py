#!/usr/bin/env python3
"""Backfill 1-min OHLCV bar data for all trading dates missing bar files.

Reads all unique trading dates from trades_derived, fetches bars for any
date that doesn't already have a bar file, and reports results.

Usage:
    python scripts/backfill_bars.py [--dry-run]

Options:
    --dry-run   Print what would be fetched without calling the API.
"""

import argparse
import json
import logging
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from dotenv import load_dotenv

load_dotenv()

import pandas as pd

from adapters.broker.schwab.api_client import ApiError, SchwabApiClient
from adapters.broker.schwab.oauth_client import OAuthError, SchwabOAuthClient

logger = logging.getLogger(__name__)

JOURNAL_PATH = Path("data/output/journal.xlsx")


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[backfill_bars] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)


def _insert_bars_to_db(symbol: str, trade_date: date, candles: list) -> None:
    """Insert candles into SQLite DB. Skips duplicates silently."""
    try:
        from sqlalchemy.dialects.sqlite import insert as sqlite_insert

        from core_os.db.engine import SessionLocal
        from core_os.db.models import Bar

        session = SessionLocal()
        try:
            for c in candles:
                try:
                    ts = datetime.utcfromtimestamp(c["datetime"] / 1000) - timedelta(hours=8)
                except (KeyError, TypeError, ValueError) as exc:
                    logger.warning("Skipping malformed candle: %s", exc)
                    continue

                stmt = sqlite_insert(Bar).values(
                    symbol=symbol,
                    date=trade_date.isoformat(),
                    timestamp=ts,
                    open=float(c["open"]),
                    high=float(c["high"]),
                    low=float(c["low"]),
                    close=float(c["close"]),
                    volume=int(c.get("volume", 0)),
                ).on_conflict_do_nothing(index_elements=["symbol", "timestamp"])
                session.execute(stmt)

            session.commit()
        except Exception as exc:
            session.rollback()
            logger.warning("DB insert failed for %s %s: %s", symbol, trade_date, exc)
        finally:
            session.close()
    except ImportError:
        logger.warning("SQLAlchemy not available — skipping DB insert for %s %s", symbol, trade_date)
MARKET_DATA_DIR = Path("artifacts/market_data")


def _get_dates_and_symbols() -> dict[date, list[str]]:
    """Return {trade_date: [symbols]} for all dates in trades_derived."""
    df = pd.read_excel(JOURNAL_PATH, sheet_name="trades_derived")
    df["open_timestamp"] = pd.to_datetime(df["open_timestamp"])
    df["trade_date"] = df["open_timestamp"].dt.date
    result: dict[date, list[str]] = {}
    for trade_date, group in df.groupby("trade_date"):
        syms = sorted(group["symbol"].dropna().unique().tolist())
        result[trade_date] = [str(s) for s in syms]
    return result


def _missing_dates(dates_symbols: dict[date, list[str]]) -> dict[date, list[str]]:
    """Return only dates where at least one symbol is missing a bar file."""
    missing: dict[date, list[str]] = {}
    for trade_date, symbols in sorted(dates_symbols.items()):
        missing_syms = [
            s for s in symbols
            if not (MARKET_DATA_DIR / trade_date.isoformat() / f"{s}_1min.json").exists()
        ]
        if missing_syms:
            missing[trade_date] = missing_syms
    return missing


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    parser = argparse.ArgumentParser(description="Backfill missing 1-min bar data.")
    parser.add_argument("--dry-run", action="store_true", help="Print plan without fetching.")
    args = parser.parse_args()

    dates_symbols = _get_dates_and_symbols()
    missing = _missing_dates(dates_symbols)

    if not missing:
        _log("All trading dates already have bar data. Nothing to do.")
        return

    _log(f"Dates needing bars: {len(missing)} / {len(dates_symbols)}")

    if args.dry_run:
        for d, syms in sorted(missing.items()):
            _log(f"  {d}  {syms}")
        return

    try:
        oauth = SchwabOAuthClient.from_env()
    except OAuthError as exc:
        _log(f"Error: {exc}", error=True)
        sys.exit(1)

    api = SchwabApiClient(oauth)

    fetched = 0
    empty = 0
    errors = 0

    for trade_date, symbols in sorted(missing.items()):
        out_dir = MARKET_DATA_DIR / trade_date.isoformat()
        out_dir.mkdir(parents=True, exist_ok=True)

        for symbol in symbols:
            out_path = out_dir / f"{symbol}_1min.json"
            try:
                data = api.get_price_history(
                    symbol=symbol,
                    start_date=trade_date,
                    end_date=trade_date,
                    frequency_type="minute",
                    frequency=1,
                )
                candle_count = len(data.get("candles", []))
                if candle_count == 0:
                    _log(f"{trade_date}  {symbol}: 0 candles — outside API window, skipping")
                    empty += 1
                else:
                    out_path.write_text(json.dumps(data, indent=2))
                    _insert_bars_to_db(symbol, trade_date, data["candles"])
                    _log(f"{trade_date}  {symbol}: {candle_count} candles saved")
                    fetched += 1
            except ApiError as exc:
                _log(f"{trade_date}  {symbol}: ERROR — {exc}", error=True)
                errors += 1

    _log(f"Done. Fetched: {fetched}  |  Outside window: {empty}  |  Errors: {errors}")
    if fetched > 0:
        _log("Re-run journal_derive_trades.py to recompute tags with new bar data:")
        _log("  python scripts/journal_derive_trades.py")


if __name__ == "__main__":
    main()
