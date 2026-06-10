#!/usr/bin/env python3
"""One-time idempotent migration: journal.xlsx → SQLite fills + trades tables.

Reads fills_clean and trades_derived sheets from journal.xlsx and inserts
rows into the SQLite fills and trades tables.  Skips rows that already exist
(fill_id / trade_id conflict).  Safe to re-run; no rows are modified on
subsequent invocations.

Manual fields (execution_quality, mistake_tag) are preserved from xlsx
during migration — they are written as-is on first insert.

Usage:
    python scripts/migrate_journal_to_sqlite.py [--journal PATH] [--dry-run]

    --journal   Path to journal.xlsx (default: data/output/journal.xlsx)
    --dry-run   Read and count rows without writing to SQLite
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

try:
    import pandas as pd
except ImportError:
    print("Missing dependency: pandas. Run: pip install pandas openpyxl", file=sys.stderr)
    sys.exit(1)

from sqlalchemy.exc import IntegrityError

from core_os.db.engine import SessionLocal
from core_os.db.models import FillRecord, TradeRecord


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[migrate_journal_to_sqlite] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)


def _safe_float(val) -> Optional[float]:
    """Convert pandas scalar to float, returning None for NaN/None."""
    if val is None:
        return None
    try:
        import math
        f = float(val)
        return None if math.isnan(f) else f
    except (TypeError, ValueError):
        return None


def _safe_str(val) -> Optional[str]:
    """Convert pandas scalar to str, returning None for NaN/None."""
    if val is None:
        return None
    try:
        import math
        if isinstance(val, float) and math.isnan(val):
            return None
    except TypeError:
        pass
    s = str(val).strip()
    return s if s else None


def _safe_int(val) -> Optional[int]:
    """Convert pandas scalar to int, returning None for NaN/None."""
    f = _safe_float(val)
    return None if f is None else int(f)


def migrate_fills(journal_path: Path, session, dry_run: bool) -> tuple[int, int]:
    """Migrate fills_clean → fills table.  Returns (inserted, skipped)."""
    _log("Loading fills_clean sheet...")
    try:
        df = pd.read_excel(str(journal_path), sheet_name="fills_clean")
    except Exception as exc:
        _log(f"Could not read fills_clean: {exc}", error=True)
        return 0, 0

    # Identify fill_id column (column L = index 11 in 0-based)
    if "fill_id" not in df.columns:
        _log("fills_clean has no fill_id column — skipping fills migration.", error=True)
        return 0, 0

    inserted = 0
    skipped = 0
    DISPLAY_TZ = "America/Los_Angeles"
    from zoneinfo import ZoneInfo

    for _, row in df.iterrows():
        fill_id = _safe_str(row.get("fill_id"))
        if not fill_id:
            skipped += 1
            continue

        # Column mapping: fills_clean uses canonical A–K columns
        # A=timestamp(col 0), B=symbol(1), C=side(2), D=quantity(3),
        # E=price(4), F=commission(5), G=fees(6), H=broker(7),
        # I=account(8), J=order_id(9), K=external_trade_id(10)
        # Column names in df are the header row values.
        ts_raw = row.get("timestamp") if "timestamp" in df.columns else row.iloc[0]
        symbol = _safe_str(row.get("symbol") if "symbol" in df.columns else row.iloc[1])
        side = _safe_str(row.get("side") if "side" in df.columns else row.iloc[2])
        quantity = _safe_float(row.get("quantity") if "quantity" in df.columns else row.iloc[3])
        price = _safe_float(row.get("price") if "price" in df.columns else row.iloc[4])
        commission = _safe_float(row.get("commission") if "commission" in df.columns else row.iloc[5])
        fees = _safe_float(row.get("fees") if "fees" in df.columns else row.iloc[6])
        broker = _safe_str(row.get("broker") if "broker" in df.columns else row.iloc[7])
        account = _safe_str(row.get("account") if "account" in df.columns else row.iloc[8])
        order_id = _safe_str(row.get("order_id") if "order_id" in df.columns else row.iloc[9])
        raw_spread = _safe_str(row.get("raw_spread") if "raw_spread" in df.columns else None)

        if not symbol or not side or quantity is None or price is None:
            skipped += 1
            continue

        # Parse timestamp: stored as naive datetime in Pacific display tz
        if ts_raw is None:
            skipped += 1
            continue
        try:
            if isinstance(ts_raw, datetime):
                ts = ts_raw
            else:
                ts = pd.Timestamp(ts_raw).to_pydatetime()
            # fills_clean stores naive Pacific — attach tz then convert to UTC
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=ZoneInfo(DISPLAY_TZ))
            ts_utc = ts.astimezone(timezone.utc)
        except Exception:
            skipped += 1
            continue

        date_str = ts_utc.strftime("%Y-%m-%d")

        if dry_run:
            inserted += 1
            continue

        record = FillRecord(
            fill_id=fill_id,
            date=date_str,
            timestamp=ts_utc,
            symbol=symbol,
            side=side,
            quantity=quantity,
            price=price,
            commission=commission,
            fees=fees,
            broker=broker,
            account=account,
            order_id=order_id,
            raw_spread=raw_spread,
        )
        try:
            with session.begin_nested():
                session.add(record)
            inserted += 1
        except IntegrityError:
            skipped += 1

    if not dry_run:
        session.commit()
    return inserted, skipped


def migrate_trades(journal_path: Path, session, dry_run: bool) -> tuple[int, int]:
    """Migrate trades_derived → trades table.  Returns (inserted, skipped)."""
    _log("Loading trades_derived sheet...")
    try:
        df = pd.read_excel(str(journal_path), sheet_name="trades_derived")
    except Exception as exc:
        _log(f"Could not read trades_derived: {exc}", error=True)
        return 0, 0

    if "trade_id" not in df.columns:
        _log("trades_derived has no trade_id column — skipping trades migration.", error=True)
        return 0, 0

    inserted = 0
    skipped = 0

    for _, row in df.iterrows():
        trade_id = _safe_str(row.get("trade_id"))
        if not trade_id:
            skipped += 1
            continue

        symbol = _safe_str(row.get("symbol"))
        direction = _safe_str(row.get("side"))  # xlsx uses "side" col for direction
        if not symbol or not direction:
            skipped += 1
            continue

        open_ts_raw = row.get("open_timestamp")
        close_ts_raw = row.get("close_timestamp")
        try:
            open_ts = pd.Timestamp(open_ts_raw).to_pydatetime() if open_ts_raw is not None else None
            close_ts = pd.Timestamp(close_ts_raw).to_pydatetime() if close_ts_raw is not None else None
        except Exception:
            skipped += 1
            continue

        if open_ts is None or close_ts is None:
            skipped += 1
            continue

        date_str = open_ts.strftime("%Y-%m-%d")

        total_quantity = _safe_float(row.get("total_quantity"))
        avg_entry_price = _safe_float(row.get("avg_entry_price"))
        avg_exit_price = _safe_float(row.get("avg_exit_price"))
        gross_pnl = _safe_float(row.get("gross_pnl"))
        total_commission = _safe_float(row.get("total_commission"))
        total_fees = _safe_float(row.get("total_fees"))
        net_pnl = _safe_float(row.get("net_pnl"))
        holding_minutes = _safe_int(row.get("holding_minutes"))
        max_abs_position = _safe_float(row.get("max_abs_position"))

        if any(v is None for v in [total_quantity, avg_entry_price, avg_exit_price,
                                    gross_pnl, total_commission, total_fees, net_pnl,
                                    holding_minutes, max_abs_position]):
            skipped += 1
            continue

        # Tag columns
        auction_state = _safe_str(row.get("auction_state")) or ""
        setup_tag = _safe_str(row.get("setup_tag")) or ""
        trade_allowed = _safe_str(row.get("trade_allowed")) or ""
        location_tag = _safe_str(row.get("location_tag")) or ""
        market_state = _safe_str(row.get("market_state")) or ""
        acceptance_type = _safe_str(row.get("acceptance_type")) or ""
        setup_quality = _safe_int(row.get("setup_quality")) or 0
        vwap_condition = _safe_str(row.get("vwap_condition")) or ""
        entry_type = _safe_str(row.get("entry_type")) or ""
        decision_quality = _safe_str(row.get("decision_quality")) or ""
        mae = _safe_float(row.get("mae"))
        mfe = _safe_float(row.get("mfe"))
        vwap_at_entry = _safe_float(row.get("vwap_at_entry"))

        # Manual fields — preserve as-is from xlsx
        execution_quality = _safe_str(row.get("execution_quality"))
        mistake_tag = _safe_str(row.get("mistake_tag"))

        if dry_run:
            inserted += 1
            continue

        record = TradeRecord(
            trade_id=trade_id,
            date=date_str,
            symbol=symbol,
            direction=direction,
            open_timestamp=open_ts,
            close_timestamp=close_ts,
            total_quantity=total_quantity,
            avg_entry_price=avg_entry_price,
            avg_exit_price=avg_exit_price,
            gross_pnl=gross_pnl,
            total_commission=total_commission,
            total_fees=total_fees,
            net_pnl=net_pnl,
            holding_minutes=holding_minutes,
            max_abs_position=max_abs_position,
            entry_fill_ids=json.dumps([]),
            exit_fill_ids=json.dumps([]),
            auction_state=auction_state,
            setup_tag=setup_tag,
            trade_allowed=trade_allowed,
            location_tag=location_tag,
            market_state=market_state,
            acceptance_type=acceptance_type,
            setup_quality=setup_quality,
            vwap_condition=vwap_condition,
            entry_type=entry_type,
            decision_quality=decision_quality,
            mae=mae,
            mfe=mfe,
            vwap_at_entry=vwap_at_entry,
            execution_quality=execution_quality,
            mistake_tag=mistake_tag,
        )
        try:
            with session.begin_nested():
                session.add(record)
            inserted += 1
        except IntegrityError:
            skipped += 1

    if not dry_run:
        session.commit()
    return inserted, skipped


def main() -> None:
    parser = argparse.ArgumentParser(description="Migrate journal.xlsx → SQLite fills + trades (idempotent)")
    parser.add_argument(
        "--journal",
        type=Path,
        default=_PROJECT_ROOT / "data" / "output" / "journal.xlsx",
        help="Path to journal.xlsx (default: data/output/journal.xlsx)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Count rows without writing to SQLite",
    )
    args = parser.parse_args()

    journal_path: Path = args.journal
    if not journal_path.exists():
        _log(f"ERROR: journal not found: {journal_path}", error=True)
        sys.exit(1)

    mode_label = "[DRY RUN] " if args.dry_run else ""
    _log(f"{mode_label}Starting migration from {journal_path}")

    session = SessionLocal()
    try:
        fills_inserted, fills_skipped = migrate_fills(journal_path, session, args.dry_run)
        _log(f"Fills: inserted={fills_inserted} skipped={fills_skipped}")

        trades_inserted, trades_skipped = migrate_trades(journal_path, session, args.dry_run)
        _log(f"Trades: inserted={trades_inserted} skipped={trades_skipped}")
    finally:
        session.close()

    _log(f"{mode_label}Migration complete.")


if __name__ == "__main__":
    main()
