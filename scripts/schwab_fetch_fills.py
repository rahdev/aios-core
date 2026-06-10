#!/usr/bin/env python3
"""Fetch fills from Schwab API and import into the journal.

Replaces the manual TOS CSV export step. Connects to the Schwab Developer
API, fetches TRADE transactions for the specified date range, maps them to
Fill objects, and imports idempotently into the Excel journal.

Prerequisites:
    - .env must contain SCHWAB_CLIENT_ID, SCHWAB_CLIENT_SECRET, SCHWAB_REFRESH_TOKEN
    - Run scripts/schwab_auth.py once to obtain the initial refresh token

Usage:
    python scripts/schwab_fetch_fills.py
    python scripts/schwab_fetch_fills.py --date 2026-03-31
    python scripts/schwab_fetch_fills.py --since 2026-03-01
    python scripts/schwab_fetch_fills.py --date 2026-03-31 --dry-run
"""

import argparse
import logging
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from dotenv import load_dotenv

load_dotenv()

from adapters.broker.schwab.api_client import ApiError, SchwabApiClient
from adapters.broker.schwab.oauth_client import OAuthError, SchwabOAuthClient
from adapters.broker.schwab.transaction_mapper import (
    MappingError,
    map_schwab_transaction_to_fill,
)
from adapters.broker.tos.import_to_excel import import_fills_from_objects

logger = logging.getLogger(__name__)

TEMPLATE_PATH = Path("data/templates/journal_template.xlsx")
OUTPUT_PATH = Path("data/output/journal.xlsx")


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[schwab_fetch_fills] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)


def _send_telegram_alert(text: str) -> None:
    """Send a Telegram alert. Fail-open — never raises."""
    import os
    import requests
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat_id   = os.getenv("TELEGRAM_CHAT_ID", "")
    if not bot_token or not chat_id:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{bot_token}/sendMessage",
            json={"chat_id": chat_id, "text": text},
            timeout=10,
        )
    except Exception:
        pass


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Fetch fills from Schwab API and import into journal."
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--date",
        type=str,
        metavar="YYYY-MM-DD",
        help="Fetch fills for a single date (default: yesterday)",
    )
    group.add_argument(
        "--since",
        type=str,
        metavar="YYYY-MM-DD",
        help="Fetch fills from this date through yesterday",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print fills without importing into journal",
    )
    parser.add_argument(
        "--workbook",
        type=Path,
        default=OUTPUT_PATH,
        help=f"Output journal path (default: {OUTPUT_PATH})",
    )
    return parser


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    args = _build_parser().parse_args()

    yesterday = date.today() - timedelta(days=1)

    if args.date:
        try:
            start_date = end_date = date.fromisoformat(args.date)
        except ValueError:
            _log(f"Error: --date must be YYYY-MM-DD, got: {args.date}", error=True)
            sys.exit(1)
    elif args.since:
        try:
            start_date = date.fromisoformat(args.since)
            end_date = yesterday
        except ValueError:
            _log(f"Error: --since must be YYYY-MM-DD, got: {args.since}", error=True)
            sys.exit(1)
    else:
        # Default: yesterday through today, so /daily_update captures both
        # the prior session (settled) and any intraday fills on the current day.
        # Deduplication is safe — same schwab_<activityId> will be skipped on re-run.
        # Note: historical CSV fills use SHA-256 fill_ids; fetching dates that were
        # already imported via CSV will not duplicate them (different ID scheme means
        # the Schwab ID won't match any existing SHA-256 ID, so avoid fetching
        # dates earlier than the Schwab API cutover date).
        start_date = yesterday
        end_date = date.today()

    _log(f"Fetching fills: {start_date} → {end_date}")

    # Connect to Schwab API
    try:
        oauth = SchwabOAuthClient.from_env()
    except OAuthError as exc:
        msg = (
            f"\U0001f534 Schwab OAuth Error (schwab_fetch_fills)\n"
            f"{exc}\n\n"
            f"Run: python scripts/schwab_auth.py"
        )
        _log(f"Error: {exc}", error=True)
        _send_telegram_alert(msg)
        sys.exit(1)

    api = SchwabApiClient(oauth)

    try:
        account_hash = api.get_account_hash()
    except ApiError as exc:
        _log(f"Error getting account hash: {exc}", error=True)
        sys.exit(1)

    # Fetch transactions
    try:
        transactions = api.get_transactions(
            account_hash=account_hash,
            start_date=start_date,
            end_date=end_date,
            types="TRADE",
        )
    except ApiError as exc:
        _log(f"Error fetching transactions: {exc}", error=True)
        sys.exit(1)

    _log(f"Fetched {len(transactions)} transaction(s) from API.")

    # Map to Fill objects
    import os
    account = os.getenv("SCHWAB_ACCOUNT_NUMBER", "")

    fills = []
    mapping_errors = []
    for txn in transactions:
        try:
            fill = map_schwab_transaction_to_fill(txn, account=account)
            if fill is not None:
                fills.append(fill)
        except MappingError as exc:
            mapping_errors.append(str(exc))

    if mapping_errors:
        for err in mapping_errors:
            _log(f"Warning: {err}")

    _log(f"Mapped {len(fills)} fill(s) (skipped {len(transactions) - len(fills)} non-TRADE).")

    if args.dry_run:
        _log("Dry run — fills not imported:")
        for f in fills:
            _log(
                f"  {f.external_trade_id}  {f.timestamp}  "
                f"{f.symbol} {f.side} {f.quantity}sh @ {f.price}"
            )
        return

    # Import into journal
    workbook = args.workbook
    template = TEMPLATE_PATH if not workbook.exists() else workbook

    try:
        added, skipped = import_fills_from_objects(
            fills=fills,
            template_path=template,
            output_path=workbook,
        )
    except Exception as exc:
        _log(f"Error importing fills: {exc}", error=True)
        sys.exit(1)

    _log(f"Done. Fills added: {added}  Skipped (duplicates): {skipped}")

    # Dual-write all fills to SQLite (fail-open — xlsx is already saved above).
    # Always run regardless of added count: xlsx and SQLite dedup independently,
    # so fills already in xlsx may still be missing from SQLite.
    try:
        from adapters.broker.tos.import_to_excel import write_fills_to_db
        db_inserted, db_skipped = write_fills_to_db(fills)
        _log(f"SQLite dual-write: inserted={db_inserted} skipped={db_skipped}")
    except Exception as exc:
        _log(f"WARNING: SQLite dual-write failed (xlsx already saved): {exc}", error=True)


if __name__ == "__main__":
    main()
