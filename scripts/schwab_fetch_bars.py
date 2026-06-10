#!/usr/bin/env python3
"""Fetch 1-min OHLCV bar data from Schwab API for all symbols traded on a date.

Bar data is saved to artifacts/market_data/YYYY-MM-DD/<SYMBOL>_1min.json
for deterministic replay. A6 reads from these saved artifacts — never
re-fetches live during analysis.

Prerequisites:
    - .env must contain SCHWAB_CLIENT_ID, SCHWAB_CLIENT_SECRET, SCHWAB_REFRESH_TOKEN

Usage:
    python scripts/schwab_fetch_bars.py --date 2026-03-31
"""

import argparse
import json
import logging
import sys
from datetime import date, datetime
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
MARKET_DATA_DIR = Path("artifacts/market_data")


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[schwab_fetch_bars] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)


def _get_traded_symbols(target_date: date) -> list[str]:
    """Return symbols traded on target_date.

    Priority:
    1. intraday_fills table — real-time intraday data (fills_daemon writes here)
    2. trades table — EOD derived trades (populated by journal_derive_trades.py)
    3. journal.xlsx trades_derived sheet — pre-A11 fallback
    """
    from core_os.db.engine import SessionLocal
    from sqlalchemy import text

    try:
        with SessionLocal() as session:
            # 1. intraday_fills — available during market hours
            rows = session.execute(
                text(
                    "SELECT DISTINCT symbol FROM intraday_fills "
                    "WHERE date = :dt AND symbol IS NOT NULL"
                ),
                {"dt": target_date.isoformat()},
            ).fetchall()
            symbols = [str(r[0]) for r in rows if r[0]]
            if symbols:
                return symbols

            # 2. trades — available EOD after journal_derive_trades.py runs
            rows = session.execute(
                text(
                    "SELECT DISTINCT symbol FROM trades "
                    "WHERE date(open_timestamp) = :dt AND symbol IS NOT NULL"
                ),
                {"dt": target_date.isoformat()},
            ).fetchall()
            symbols = [str(r[0]) for r in rows if r[0]]
            if symbols:
                return symbols
    except Exception as exc:
        logger.warning("DB symbol lookup failed, falling back to xlsx: %s", exc)

    # 3. Fallback: xlsx (pre-A11 journals)
    try:
        df = pd.read_excel(JOURNAL_PATH, sheet_name="trades_derived")
        df["open_timestamp"] = pd.to_datetime(df["open_timestamp"])
        day_df = df[df["open_timestamp"].dt.date == target_date]
        symbols = day_df["symbol"].dropna().unique().tolist()
        return [str(s) for s in symbols]
    except Exception as exc:
        logger.warning("Could not read trades_derived: %s", exc)
        return []


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Fetch 1-min OHLCV bar data for symbols traded on a date."
    )
    parser.add_argument(
        "--date",
        type=str,
        required=True,
        metavar="YYYY-MM-DD",
        help="Target date (YYYY-MM-DD)",
    )
    parser.add_argument(
        "--symbols",
        type=str,
        nargs="+",
        metavar="SYMBOL",
        help="Override symbol list (default: auto-detect from trades_derived)",
    )
    return parser


def _write_bars_to_db(symbol: str, date_str: str, data: dict) -> None:
    """Write candles from Schwab API response to the Bar table (fail-open, skip duplicates).

    Uses begin_nested() savepoints so a duplicate IntegrityError on one bar does not
    roll back prior successful inserts in the same session.
    Timestamps stored as UTC-8 naive (PST fixed offset) to match existing bar storage convention.
    """
    from datetime import timedelta
    from datetime import timezone as tz
    from sqlalchemy.exc import IntegrityError
    from core_os.db.engine import SessionLocal
    from core_os.db.models import Bar

    candles = data.get("candles", [])
    if not candles:
        return
    inserted = skipped = 0
    try:
        with SessionLocal() as session:
            for c in candles:
                # Convert epoch-ms → UTC → subtract 8h to get PST-naive (matches bar storage)
                ts = datetime.fromtimestamp(c["datetime"] / 1000, tz=tz.utc).replace(tzinfo=None) - timedelta(hours=8)
                try:
                    with session.begin_nested():
                        session.add(Bar(
                            symbol=symbol,
                            date=date_str,
                            timestamp=ts,
                            open=c["open"],
                            high=c["high"],
                            low=c["low"],
                            close=c["close"],
                            volume=int(c["volume"]),
                        ))
                    inserted += 1
                except IntegrityError:
                    skipped += 1
            session.commit()
        _log(f"  DB write {symbol}: inserted={inserted} skipped={skipped}")
    except Exception as exc:
        _log(f"  WARNING: DB write failed for {symbol}: {exc}", error=True)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    args = _build_parser().parse_args()

    try:
        target_date = date.fromisoformat(args.date)
    except ValueError:
        _log(f"Error: --date must be YYYY-MM-DD, got: {args.date}", error=True)
        sys.exit(1)

    if args.symbols:
        symbols = args.symbols
    else:
        symbols = _get_traded_symbols(target_date)

    if not symbols:
        _log(f"No symbols found for {target_date}. Use --symbols to specify manually.")
        sys.exit(0)

    _log(f"Fetching 1-min bars for {target_date}: {', '.join(symbols)}")

    try:
        oauth = SchwabOAuthClient.from_env()
    except OAuthError as exc:
        _log(f"Error: {exc}", error=True)
        sys.exit(1)

    api = SchwabApiClient(oauth)

    out_dir = MARKET_DATA_DIR / target_date.isoformat()
    out_dir.mkdir(parents=True, exist_ok=True)

    for symbol in symbols:
        out_path = out_dir / f"{symbol}_1min.json"
        if out_path.exists():
            _log(f"  Skipped fetch (already exists): {out_path}")
            try:
                data = json.loads(out_path.read_text())
            except (json.JSONDecodeError, OSError) as exc:
                _log(f"  WARNING: could not read cached JSON for {symbol}: {exc}", error=True)
                continue
        else:
            try:
                data = api.get_price_history(
                    symbol=symbol,
                    start_date=target_date,
                    end_date=target_date,
                    frequency_type="minute",
                    frequency=1,
                )
                out_path.write_text(json.dumps(data, indent=2))
                candle_count = len(data.get("candles", []))
                _log(f"  Saved: {out_path}  ({candle_count} candles)")
            except ApiError as exc:
                _log(f"  Error fetching {symbol}: {exc}", error=True)
                continue

        _write_bars_to_db(symbol, target_date.isoformat(), data)


if __name__ == "__main__":
    main()
