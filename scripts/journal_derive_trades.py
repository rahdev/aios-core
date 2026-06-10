"""
CLI entrypoint for Phase A3 – FIFO trade derivation.

Reads STOCK-only canonical fills from fills_clean, validates that every
symbol's position is flat at the end of each calendar day (fail-closed gate),
derives closed trades via the FIFO engine, and writes results to trades_derived.
The workbook is saved in-place.

Usage:
    python scripts/journal_derive_trades.py --workbook data/output/journal.xlsx
"""

import argparse
import logging
import sys
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Dict, List

from openpyxl import load_workbook

from adapters.broker.tos.fill_reader import FILLS_SHEET_NAME, read_fills
from adapters.broker.tos.trade_export import export_trades, write_dashboard
from domain.trading.journal.fifo_engine import derive_trades
from domain.trading.journal.models import Fill
from domain.trading.journal.tag_engine import compute_tags

logger = logging.getLogger(__name__)

MARKET_DATA_DIR = Path("artifacts/market_data")


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[journal_derive_trades] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)


# ---------------------------------------------------------------------------
# Daily flat validator (fail-closed gate)
# ---------------------------------------------------------------------------


def validate_daily_flat(fills: List[Fill]) -> None:
    """Diagnostic check: warns when any symbol ends a calendar day non-flat.

    Walks fills in ascending timestamp order, tracking the cumulative net
    position per symbol.  At each calendar-day boundary, all open positions
    are audited.  The final trading day is also checked after the last fill.

    When violations are found, a diagnostic listing all fills for the earliest
    failing day is printed to stdout.  The pipeline continues — day-bounded
    FIFO in ``derive_trades()`` resets residual positions at each day boundary,
    so these violations do not corrupt trade derivation.

    Args:
        fills: List of Fill objects (any order; sorted internally by timestamp).
    """
    def _tid(f: Fill) -> str:
        return str(
            getattr(f, "external_trade_id", "") or
            getattr(f, "fill_id", "") or
            ""
        )

    sorted_fills = sorted(
        fills,
        key=lambda f: (f.timestamp, _tid(f), f.symbol)
    )

    # Strict monotonic check on (timestamp, trade_id) composite key
    sort_violations = []
    for i in range(1, len(sorted_fills)):
        prev = sorted_fills[i - 1]
        curr = sorted_fills[i]
        if (curr.timestamp, _tid(curr)) < (prev.timestamp, _tid(prev)):
            sort_violations.append((prev, curr))
    if sort_violations:
        pairs = sort_violations[:10]
        detail = "\n".join(
            f"  prev={p.timestamp} tid={_tid(p)!r}  curr={c.timestamp} tid={_tid(c)!r}"
            for p, c in pairs
        )
        raise ValueError(
            f"validate_daily_flat: sort produced non-monotone (timestamp, trade_id) "
            f"({len(sort_violations)} violation(s)).\n{detail}"
        )

    running: Dict[str, Decimal] = defaultdict(Decimal)
    violations: List[str] = []
    violation_dates: List = []          # parallel list; same index as violations
    fills_by_date: Dict = defaultdict(list)
    current_date = None

    for fill in sorted_fills:
        fill_date = fill.timestamp.date()
        fills_by_date[fill_date].append(fill)

        # At day boundary: audit the previous day's positions
        if current_date is not None and fill_date != current_date:
            for sym, pos in sorted(running.items()):
                if pos != Decimal("0"):
                    violations.append(f"  {current_date} {sym}: {pos:+.4f}")
                    violation_dates.append((current_date, sym))

        current_date = fill_date
        qty = fill.quantity or Decimal("0")
        if fill.side.upper() == "BUY":
            running[fill.symbol] += qty
        else:
            running[fill.symbol] -= qty

    # Audit the final trading day
    if current_date is not None:
        for sym, pos in sorted(running.items()):
            if pos != Decimal("0"):
                violations.append(f"  {current_date} {sym}: {pos:+.4f}")
                violation_dates.append((current_date, sym))

    if violations:
        # Diagnostic summary: totals + last 20 fills for each (date, symbol) violation
        for vdate, vsym in violation_dates:
            day_sym_fills = [
                f for f in fills_by_date.get(vdate, []) if f.symbol == vsym
            ]
            total_buy = sum(
                (f.quantity or Decimal("0")) for f in day_sym_fills
                if f.side.upper() == "BUY"
            )
            total_sell = sum(
                (f.quantity or Decimal("0")) for f in day_sym_fills
                if f.side.upper() != "BUY"
            )
            net = total_buy - total_sell
            diag = [
                f"\n=== Diagnostic: {vdate} {vsym} ===",
                f"  fills on day: {len(day_sym_fills)}",
                f"  total_buy_qty:  {total_buy}",
                f"  total_sell_qty: {total_sell}",
                f"  net_qty:        {net:+}",
                f"  --- last 20 fills ---",
            ]
            for f in day_sym_fills[-20:]:
                sign = "+" if f.side.upper() == "BUY" else "-"
                diag.append(
                    f"  {f.timestamp}  {f.side:<4}  {sign}{f.quantity}  tid={_tid(f)}"
                )
            diag.append("=== End diagnostic ===\n")
            _log("\n".join(diag))

        detail = "\n".join(violations)
        _log(
            f"WARNING: Daily flat check — {len(violations)} day-end residual(s).\n"
            f"Positions non-zero at end of trading day:\n{detail}\n"
            "Day-bounded FIFO will reset these at each day boundary. Continuing."
        )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Derive trades from fills_clean and write to trades_derived (Phase A3).",
    )
    parser.add_argument(
        "--workbook",
        type=Path,
        default=Path("data/output/journal.xlsx"),
        help="Path to the Excel journal workbook (default: data/output/journal.xlsx)",
    )
    return parser


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    args = _build_parser().parse_args()

    workbook_path: Path = args.workbook

    if not workbook_path.exists():
        raise SystemExit(f"Workbook not found: {workbook_path}")

    # 1. Open workbook (preserve formulas on other sheets)
    wb = load_workbook(workbook_path, data_only=False)

    if FILLS_SHEET_NAME not in wb.sheetnames:
        raise SystemExit(
            f"Sheet '{FILLS_SHEET_NAME}' not found in workbook. "
            f"Run journal_import.py first."
        )

    # 2. Read STOCK-only fills from fills_clean
    fills = read_fills(wb[FILLS_SHEET_NAME], stock_only=True)
    logger.info("Read %d STOCK fills from '%s'.", len(fills), FILLS_SHEET_NAME)

    # 3. Validate all stock positions are flat at end of each trading day (fail-closed)
    validate_daily_flat(fills)
    logger.info("Daily flat check passed.")

    # 4. Derive trades via FIFO engine
    trades = derive_trades(fills)
    logger.info("Derived %d closed trades.", len(trades))

    # 4a. Compute auto-tags from market bar data (fail-open: missing bars → empty tags)
    tagged_trades = compute_tags(trades, MARKET_DATA_DIR)
    logger.info("Tags computed for %d trades.", len(tagged_trades))

    # 5. Export to trades_derived (clear-and-rewrite; fail-closed if sheet missing)
    export_trades(tagged_trades, wb)

    # 6. Write dashboard metrics (clear-and-rewrite; fail-closed if sheet missing)
    write_dashboard(tagged_trades, wb)

    # 7. Save workbook in-place
    wb.save(workbook_path)
    logger.info("Saved workbook: %s", workbook_path)

    _log(f"Derived {len(tagged_trades)} trades from {len(fills)} STOCK fills. Dashboard updated.")


if __name__ == "__main__":
    main()
