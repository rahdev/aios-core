#!/usr/bin/env python3
"""Daily integrity check: confirm bars.db matches journal.xlsx and get_summary matches dashboard.

Checks performed:
1. Fill count — SQLite total vs xlsx fills_clean row count
2. Trade count — SQLite total vs xlsx trades_derived row count
3. Pipeline error scan — recent run_daily_pipeline log for SQLite write warnings
4. Manual fields — execution_quality/mistake_tag row counts SQLite vs xlsx
5. P&L delta — get_summary (SQLite) net P&L vs xlsx trades_derived net_pnl sum

Sends a Telegram report with all results. Fail-open: never raises on Telegram failure.

Usage:
    python scripts/journal_integrity_check.py
    python scripts/journal_integrity_check.py --date 2026-05-01
    python scripts/journal_integrity_check.py --journal data/output/journal.xlsx
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import date, datetime
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from dotenv import load_dotenv
load_dotenv()

try:
    import pandas as pd
    import requests
except ImportError as e:
    print(f"Missing dependency: {e}. Run: pip install pandas openpyxl requests", file=sys.stderr)
    sys.exit(1)


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[journal_integrity_check] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)


def _send_telegram(text: str) -> None:
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "")
    if not bot_token or not chat_id:
        _log("TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not set — skipping Telegram.", error=True)
        return
    try:
        if len(text) > 4000:
            text = text[:4000] + "\n\n[truncated]"
        resp = requests.post(
            f"https://api.telegram.org/bot{bot_token}/sendMessage",
            json={"chat_id": chat_id, "text": text},
            timeout=10,
        )
        if resp.ok:
            _log(f"Telegram report sent ({len(text)} chars).")
        else:
            _log(f"Telegram error {resp.status_code}: {resp.text}", error=True)
    except Exception as exc:
        _log(f"Telegram send failed (fail-open): {exc}", error=True)


def _check_fill_counts(journal_path: Path, session) -> tuple[str, bool]:
    """Compare SQLite fill count vs xlsx fills_clean row count."""
    from core_os.db.models import FillRecord
    sqlite_count = session.query(FillRecord).count()

    try:
        df = pd.read_excel(str(journal_path), sheet_name="fills_clean")
        # Count only rows with a valid fill_id — matches what SQLite stores
        xlsx_count = int(df["fill_id"].notna().sum()) if "fill_id" in df.columns else len(df)
    except Exception as exc:
        return f"Fills  — SQLite: {sqlite_count:,}  xlsx: ERROR ({exc})", True

    delta = sqlite_count - xlsx_count
    flag = delta != 0
    marker = "⚠️ " if flag else ""
    return (
        f"Fills  — SQLite: {sqlite_count:,}  xlsx: {xlsx_count:,}  delta: {marker}{delta:+d}",
        flag,
    )


def _check_trade_counts(journal_path: Path, session) -> tuple[str, bool]:
    """Compare SQLite trade count vs xlsx trades_derived row count."""
    from core_os.db.models import TradeRecord
    sqlite_count = session.query(TradeRecord).count()

    try:
        df = pd.read_excel(str(journal_path), sheet_name="trades_derived")
        xlsx_count = len(df)
    except Exception as exc:
        return f"Trades — SQLite: {sqlite_count:,}  xlsx: ERROR ({exc})", True

    delta = sqlite_count - xlsx_count
    flag = delta != 0
    marker = "⚠️ " if flag else ""
    return (
        f"Trades — SQLite: {sqlite_count:,}  xlsx: {xlsx_count:,}  delta: {marker}{delta:+d}",
        flag,
    )


def _check_manual_fields(journal_path: Path, session) -> tuple[str, bool]:
    """Check manual fields (execution_quality, mistake_tag) preserved in SQLite vs xlsx."""
    from core_os.db.models import TradeRecord
    from sqlalchemy import or_

    sqlite_count = session.query(TradeRecord).filter(
        or_(
            TradeRecord.execution_quality.isnot(None),
            TradeRecord.mistake_tag.isnot(None),
        )
    ).count()

    try:
        df = pd.read_excel(str(journal_path), sheet_name="trades_derived")
        xlsx_count = 0
        if "execution_quality" in df.columns or "mistake_tag" in df.columns:
            eq = df.get("execution_quality", pd.Series(dtype=str)).fillna("").astype(str).str.strip()
            mt = df.get("mistake_tag", pd.Series(dtype=str)).fillna("").astype(str).str.strip()
            xlsx_count = int(((eq != "") | (mt != "")).sum())
    except Exception as exc:
        return f"Manual fields: SQLite: {sqlite_count}  xlsx: ERROR ({exc})", True

    flag = sqlite_count < xlsx_count
    marker = "⚠️ " if flag else ""
    return (
        f"Manual fields: {marker}{sqlite_count}/{xlsx_count} intact",
        flag,
    )


def _check_pipeline_errors() -> tuple[str, bool]:
    """Scan most recent run_daily_pipeline log for SQLite write warnings."""
    log_dir = _PROJECT_ROOT / "artifacts" / "logs"
    pattern = "daily_pipeline_*.log"
    logs = sorted(log_dir.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)

    if not logs:
        return "Pipeline errors: No log found", False

    recent_log = logs[0]
    try:
        text = recent_log.read_text(errors="replace")
        matches = text.count("WARNING: export_trades_to_db failed")
        if matches == 0:
            return "Pipeline errors: None", False
        else:
            return f"Pipeline errors: ⚠️ {matches} WARNING(s) in {recent_log.name}", True
    except Exception as exc:
        return f"Pipeline errors: ERROR reading log ({exc})", True


def _check_pnl_delta(journal_path: Path, session) -> tuple[str, bool]:
    """Compare get_summary net P&L (SQLite) vs xlsx trades_derived net_pnl sum."""
    from decimal import Decimal
    from core_os.db.models import TradeRecord
    from adapters.broker.tos.trade_export import _compute_summary
    from domain.trading.journal.models import Trade

    rows = session.query(TradeRecord).order_by(TradeRecord.open_timestamp).all()

    sqlite_pnl: float | None = None
    try:
        trades = []
        for r in rows:
            t = Trade(
                trade_id=r.trade_id,
                symbol=r.symbol,
                direction=r.direction,
                open_timestamp=r.open_timestamp,
                close_timestamp=r.close_timestamp,
                total_quantity=Decimal(str(r.total_quantity)),
                avg_entry_price=Decimal(str(r.avg_entry_price)),
                avg_exit_price=Decimal(str(r.avg_exit_price)),
                gross_pnl=Decimal(str(r.gross_pnl)),
                total_commission=Decimal(str(r.total_commission)),
                total_fees=Decimal(str(r.total_fees)),
                net_pnl=Decimal(str(r.net_pnl)),
                holding_minutes=r.holding_minutes or 0,
                max_abs_position=Decimal(str(r.max_abs_position or 0)),
                auction_state=r.auction_state or "",
                setup_tag=r.setup_tag or "",
                trade_allowed=r.trade_allowed or "",
                location_tag=r.location_tag or "",
                market_state=r.market_state or "",
                acceptance_type=r.acceptance_type or "",
                setup_quality=r.setup_quality or 0,
                vwap_condition=r.vwap_condition or "",
            )
            trades.append(t)
        summary = _compute_summary(trades)
        sqlite_pnl = round(float(summary.get("all_time_pnl", 0.0)), 2)
    except Exception as exc:
        return f"Net P&L — get_summary: ERROR ({exc})", True

    try:
        df = pd.read_excel(str(journal_path), sheet_name="trades_derived")
        xlsx_pnl = round(float(df["net_pnl"].sum()), 2) if "net_pnl" in df.columns else None
    except Exception as exc:
        return f"Net P&L — get_summary: ${sqlite_pnl:,.2f}  xlsx: ERROR ({exc})", True

    if xlsx_pnl is None:
        return f"Net P&L — get_summary: ${sqlite_pnl:,.2f}  xlsx: no net_pnl column", True

    delta = round(sqlite_pnl - xlsx_pnl, 2)
    flag = abs(delta) > 0.01
    marker = "⚠️ " if flag else ""
    return (
        f"Net P&L — get_summary: ${sqlite_pnl:,.2f}  xlsx: ${xlsx_pnl:,.2f}  delta: {marker}${delta:+.2f}",
        flag,
    )


def run_integrity_check(check_date: date, journal_path: Path) -> str:
    """Run all integrity checks and return the formatted report string."""
    from core_os.db.engine import SessionLocal

    _log(f"Starting integrity check for {check_date.isoformat()}...")
    session = SessionLocal()
    issues: list[str] = []
    lines: list[str] = []

    try:
        fill_line, fill_flag = _check_fill_counts(journal_path, session)
        trade_line, trade_flag = _check_trade_counts(journal_path, session)
        manual_line, manual_flag = _check_manual_fields(journal_path, session)
        pipeline_line, pipeline_flag = _check_pipeline_errors()
        pnl_line, pnl_flag = _check_pnl_delta(journal_path, session)
    finally:
        session.close()

    for line, flag, label in [
        (fill_line, fill_flag, "fill count mismatch"),
        (trade_line, trade_flag, "trade count mismatch"),
        (manual_line, manual_flag, "manual fields wiped"),
        (pipeline_line, pipeline_flag, "pipeline errors"),
        (pnl_line, pnl_flag, "P&L delta"),
    ]:
        lines.append(line)
        if flag:
            issues.append(label)

    overall = "✅ Clean" if not issues else f"⚠️ {len(issues)} issue(s): {', '.join(issues)}"

    report = "\n".join([
        f"{'✅' if not issues else '⚠️'} Journal Integrity: {check_date.isoformat()}",
        *lines,
        "",
        f"Overall: {overall}",
    ])

    _log(f"Check complete. {overall}")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Daily journal integrity check (WF29)")
    parser.add_argument(
        "--date",
        type=date.fromisoformat,
        default=date.today(),
        help="Report date label (default: today). Note: checks compare all-time totals, not per-day.",
    )
    parser.add_argument(
        "--journal",
        type=Path,
        default=_PROJECT_ROOT / "data" / "output" / "journal.xlsx",
        help="Path to journal.xlsx",
    )
    parser.add_argument(
        "--no-telegram",
        action="store_true",
        default=False,
        help="Print report only, skip Telegram send",
    )
    args = parser.parse_args()

    if not args.journal.exists():
        _log(f"ERROR: journal not found: {args.journal}", error=True)
        sys.exit(1)

    report = run_integrity_check(args.date, args.journal)
    print(report)

    if not args.no_telegram:
        _send_telegram(report)


if __name__ == "__main__":
    main()
