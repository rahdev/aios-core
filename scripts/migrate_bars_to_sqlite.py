#!/usr/bin/env python3
"""One-time migration: load all existing JSON bar files into SQLite.

Idempotent — uses UniqueConstraint on (symbol, timestamp) so safe to re-run;
duplicate bars are silently skipped.

Usage:
    python scripts/migrate_bars_to_sqlite.py [--dry-run]

Options:
    --dry-run   Print what would be inserted without writing to DB.
"""

import argparse
import hashlib
import json
import logging
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from core_os.audit.audit_log import AuditLogger
from core_os.safety.kill_switch import is_kill_switch_active
from core_os.schemas.validate import validate

logger = logging.getLogger(__name__)

MARKET_DATA_DIR = Path("artifacts/market_data")
ARTIFACTS_TRADING_DIR = Path("artifacts/trading")


def _epoch_ms_to_pst(epoch_ms: int) -> datetime:
    """Convert epoch milliseconds (UTC) to naive PST datetime (UTC-8)."""
    return datetime.utcfromtimestamp(epoch_ms / 1000) - timedelta(hours=8)


def _load_json_file(path: Path) -> dict | None:
    """Load and parse a JSON bar file. Returns None on error."""
    try:
        with path.open("r") as fh:
            return json.load(fh)
    except Exception as exc:
        logger.warning("Could not read %s: %s", path, exc)
        return None


def _collect_json_files(market_data_dir: Path) -> list[Path]:
    """Return sorted list of all *_1min.json paths under market_data_dir."""
    return sorted(market_data_dir.glob("*/*_1min.json"))


def _insert_candles(session, symbol: str, trade_date: str, candles: list, dry_run: bool) -> tuple[int, int]:
    """Insert candles into DB. Returns (inserted, skipped) counts."""
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    from core_os.db.models import Bar

    inserted = 0
    skipped = 0

    for c in candles:
        try:
            ts = _epoch_ms_to_pst(c["datetime"])
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("Skipping malformed candle in %s/%s: %s", trade_date, symbol, exc)
            skipped += 1
            continue

        if dry_run:
            inserted += 1
            continue

        stmt = sqlite_insert(Bar).values(
            symbol=symbol,
            date=trade_date,
            timestamp=ts,
            open=float(c["open"]),
            high=float(c["high"]),
            low=float(c["low"]),
            close=float(c["close"]),
            volume=int(c.get("volume", 0)),
        ).on_conflict_do_nothing(index_elements=["symbol", "timestamp"])

        result = session.execute(stmt)
        if result.rowcount > 0:
            inserted += 1
        else:
            skipped += 1

    return inserted, skipped


def _save_input_snapshot(
    audit: AuditLogger,
    file_list: list[str],
) -> tuple[str, Path]:
    """Save list of files to be processed as a deterministic input snapshot."""
    payload = {"files": file_list, "count": len(file_list)}
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    run_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    out_dir = ARTIFACTS_TRADING_DIR / run_date
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"migration_input_{digest[:12]}.json"
    out_path.write_text(json.dumps(payload, indent=2))
    return digest, out_path


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    parser = argparse.ArgumentParser(description="Migrate JSON bar files to SQLite.")
    parser.add_argument("--dry-run", action="store_true", help="Print plan without writing to DB.")
    args = parser.parse_args()

    # --- Kill switch check ---
    if is_kill_switch_active():
        print("STOP_TRADING kill switch is active. Aborting migration.")
        sys.exit(1)

    audit = AuditLogger(domain="trading")

    # --- Collect input files ---
    json_files = _collect_json_files(MARKET_DATA_DIR)
    if not json_files:
        print("No JSON bar files found. Nothing to migrate.")
        sys.exit(0)

    file_list = [str(p) for p in json_files]
    input_hash, snapshot_path = _save_input_snapshot(audit, file_list)

    audit.log(
        "bars_migration_start",
        data={
            "files_found": len(json_files),
            "dry_run": args.dry_run,
            "input_snapshot": str(snapshot_path),
            "input_hash": input_hash,
        },
    )

    if args.dry_run:
        print(f"[DRY RUN] Would process {len(json_files)} JSON files:")
        for p in json_files:
            print(f"  {p}")
        print("No data written.")
        return

    # --- Import DB objects here (after kill switch check) ---
    from core_os.db.engine import SessionLocal
    from core_os.db.models import Bar  # noqa: F401 — ensures table is registered

    total_inserted = 0
    total_skipped = 0
    date_entries = []

    session = SessionLocal()
    try:
        for json_path in json_files:
            # Extract date and symbol from path: artifacts/market_data/YYYY-MM-DD/SYM_1min.json
            trade_date = json_path.parent.name
            symbol = json_path.stem.replace("_1min", "")

            data = _load_json_file(json_path)
            if data is None:
                logger.warning("Skipping unreadable file: %s", json_path)
                continue

            if data.get("empty", False):
                print(f"{trade_date}  {symbol}: skipped (empty flag)")
                continue

            candles = data.get("candles", [])
            if not candles:
                print(f"{trade_date}  {symbol}: skipped (no candles)")
                continue

            inserted, skipped = _insert_candles(session, symbol, trade_date, candles, dry_run=False)
            session.commit()

            print(f"{trade_date}  {symbol}: {inserted} bars inserted, {skipped} skipped")
            total_inserted += inserted
            total_skipped += skipped
            date_entries.append(
                {"date": trade_date, "symbol": symbol, "inserted": inserted, "skipped": skipped}
            )

    except Exception as exc:
        session.rollback()
        logger.error("Migration failed: %s", exc)
        audit.log("bars_migration_error", data={"error": str(exc)})
        sys.exit(1)
    finally:
        session.close()

    # --- Build summary artifact ---
    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "files_processed": len(date_entries),
        "bars_inserted": total_inserted,
        "bars_skipped": total_skipped,
        "dates": date_entries,
    }

    # --- Schema gate on output ---
    is_valid, err = validate(summary, "bars_migration")
    if is_valid:
        audit.log("schema_validation_pass", data={"schema": "bars_migration"})
    else:
        audit.log("schema_validation_fail", data={"schema": "bars_migration", "error": err})
        logger.error("Schema validation failed: %s", err)
        sys.exit(1)

    # --- Save summary to artifacts ---
    run_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    out_dir = ARTIFACTS_TRADING_DIR / run_date
    out_dir.mkdir(parents=True, exist_ok=True)
    summary_path = out_dir / f"migration_summary_{input_hash[:12]}.json"
    summary_path.write_text(json.dumps(summary, indent=2))

    audit.log(
        "bars_migration_complete",
        data={
            "files_processed": summary["files_processed"],
            "bars_inserted": total_inserted,
            "bars_skipped": total_skipped,
            "summary_path": str(summary_path),
            "input_hash": input_hash,
        },
    )

    print()
    print(
        f"Done. Files processed: {summary['files_processed']} | "
        f"Bars inserted: {total_inserted} | "
        f"Bars skipped (duplicates): {total_skipped}"
    )
    print(f"Summary saved: {summary_path}")


if __name__ == "__main__":
    main()
