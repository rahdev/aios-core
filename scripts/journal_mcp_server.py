#!/usr/bin/env python3
"""Journal MCP Server (Phase A10).

Exposes trading data to Claude via the Model Context Protocol so Claude can
answer questions directly in conversation — no script runs, no file reads.

Tools exposed:
  get_intraday_fills   — fills from bars.db (live intraday)
  get_trades           — trades_derived sheet from journal.xlsx
  get_today_summary    — combined live + EOD summary
  get_edge             — edge_table.json filtered by tags
  get_bars             — 1-min OHLCV bars from bars.db
  get_performance_summary — P&L stats over a date range

Kill switch: if config/STOP_TRADING exists, all tool calls return an error.
Runs on Mac Mini. Claude Code connects via stdio (no ports, no Docker).
"""

import asyncio
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import pandas as pd
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool
from sqlalchemy import text

from core_os.audit.audit_log import AuditLogger
from core_os.db.engine import SessionLocal
from core_os.safety.kill_switch import is_kill_switch_active

_PACIFIC = ZoneInfo("America/Los_Angeles")
_JOURNAL_PATH = _PROJECT_ROOT / "data" / "output" / "journal.xlsx"
_EDGE_TABLE_PATH = _PROJECT_ROOT / "artifacts" / "edge_table" / "edge_table.json"

server = Server("journal")


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[journal_mcp_server] {ts} {msg}"
    print(line, file=sys.stderr, flush=True)


def _utc_to_pacific(dt: datetime) -> str | None:
    """Convert a UTC-aware or naive datetime to Pacific ISO string."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(_PACIFIC).isoformat()


def _parse_date(value: str) -> str:
    """Resolve 'today' or pass through YYYY-MM-DD."""
    if value.lower() == "today":
        return date.today().isoformat()
    return value


def _kill_switch_error() -> list[TextContent]:
    return [TextContent(type="text", text="ERROR: kill switch active (config/STOP_TRADING exists). All tool calls blocked.")]


def _audit(tool: str, args: dict, rows: int) -> None:
    logger = AuditLogger(domain="mcp", run_date=date.today().isoformat())
    logger.log("mcp_tool_call", {"step": "mcp_tool_call", "tool": tool, "args": args, "rows_returned": rows})


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------

def _get_intraday_fills(date_str: str) -> list[dict]:
    target = _parse_date(date_str)
    session = SessionLocal()
    try:
        rows = session.execute(
            text(
                "SELECT external_trade_id, timestamp, symbol, side, quantity, price, account "
                "FROM intraday_fills WHERE date = :d ORDER BY timestamp"
            ),
            {"d": target},
        ).fetchall()
        result = []
        for row in rows:
            ts = row[1]
            if isinstance(ts, str):
                ts = datetime.fromisoformat(ts)
            result.append({
                "external_trade_id": row[0],
                "timestamp": _utc_to_pacific(ts),
                "symbol": row[2],
                "side": row[3],
                "quantity": row[4],
                "price": row[5],
                "account": row[6],
            })
        return result
    finally:
        session.close()


def _get_trades(since: str, until: str) -> list[dict]:
    """Read trades from SQLite trades table for date range [since, until]."""
    since = _parse_date(since)
    until = _parse_date(until)
    from core_os.db.models import TradeRecord
    session = SessionLocal()
    try:
        rows = (
            session.query(TradeRecord)
            .filter(TradeRecord.date >= since, TradeRecord.date <= until)
            .order_by(TradeRecord.open_timestamp)
            .all()
        )
        result = []
        for r in rows:
            open_ts = r.open_timestamp
            close_ts = r.close_timestamp
            if open_ts and open_ts.tzinfo is None:
                open_ts = open_ts.replace(tzinfo=_PACIFIC)
            if close_ts and close_ts.tzinfo is None:
                close_ts = close_ts.replace(tzinfo=_PACIFIC)
            result.append({
                "trade_id": r.trade_id,
                "symbol": r.symbol,
                "side": r.direction,
                "open_timestamp": open_ts.astimezone(_PACIFIC).isoformat() if open_ts else None,
                "close_timestamp": close_ts.astimezone(_PACIFIC).isoformat() if close_ts else None,
                "total_quantity": r.total_quantity,
                "net_pnl": r.net_pnl,
                "gross_pnl": r.gross_pnl,
                "holding_minutes": r.holding_minutes,
                "decision_quality": r.decision_quality,
                "location_tag": r.location_tag,
                "setup_tag": r.setup_tag,
                "execution_quality": r.execution_quality,
                "market_state": r.market_state,
                "acceptance_type": r.acceptance_type,
                "setup_quality": r.setup_quality,
                "vwap_condition": r.vwap_condition,
                "auction_state": r.auction_state,
                "trade_allowed": r.trade_allowed,
                "entry_type": r.entry_type,
                "mistake_tag": r.mistake_tag,
                "mae": r.mae,
                "mfe": r.mfe,
            })
        return result
    finally:
        session.close()


def _get_fills_db(date_str: str, stock_only: bool = False) -> list[dict]:
    """Read fills from SQLite fills table for a specific date."""
    target = _parse_date(date_str)
    from core_os.db.models import FillRecord
    session = SessionLocal()
    try:
        query = session.query(FillRecord).filter(FillRecord.date == target).order_by(FillRecord.timestamp)
        if stock_only:
            query = query.filter(FillRecord.raw_spread.ilike("STOCK"))
        rows = query.all()
        result = []
        for r in rows:
            ts = r.timestamp
            if ts and ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            result.append({
                "fill_id": r.fill_id,
                "date": r.date,
                "timestamp": ts.astimezone(_PACIFIC).isoformat() if ts else None,
                "symbol": r.symbol,
                "side": r.side,
                "quantity": r.quantity,
                "price": r.price,
                "commission": r.commission,
                "fees": r.fees,
                "broker": r.broker,
                "account": r.account,
                "raw_spread": r.raw_spread,
            })
        return result
    finally:
        session.close()


def _get_summary_data() -> dict:
    """Compute all dashboard metrics from SQLite trades + fills tables."""
    from core_os.db.models import TradeRecord, FillRecord
    from domain.trading.journal.models import Trade, Fill
    from decimal import Decimal
    from adapters.broker.tos.trade_export import _compute_summary

    session = SessionLocal()
    try:
        trade_rows = session.query(TradeRecord).order_by(TradeRecord.open_timestamp).all()
        fill_rows = session.query(FillRecord).order_by(FillRecord.timestamp).all()
    finally:
        session.close()

    # Convert TradeRecord ORM rows → Trade domain objects for _compute_summary
    trades: list[Trade] = []
    for r in trade_rows:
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
            holding_minutes=r.holding_minutes,
            max_abs_position=Decimal(str(r.max_abs_position)),
            auction_state=r.auction_state or "",
            setup_tag=r.setup_tag or "",
            trade_allowed=r.trade_allowed or "",
            location_tag=r.location_tag or "",
            market_state=r.market_state or "",
            acceptance_type=r.acceptance_type or "",
            setup_quality=r.setup_quality or 0,
            vwap_condition=r.vwap_condition or "",
            entry_type=r.entry_type or "",
            decision_quality=r.decision_quality or "",
            mae=r.mae or 0.0,
            mfe=r.mfe or 0.0,
            vwap_at_entry=r.vwap_at_entry or 0.0,
            execution_quality=r.execution_quality or "",
            mistake_tag=r.mistake_tag or "",
        )
        trades.append(t)

    # Convert explicitly classified non-STOCK fills to Fill domain objects for options section
    options_fills: list[Fill] = []
    for r in fill_rows:
        spread = (r.raw_spread or "").strip().upper()
        if spread and spread != "STOCK" and r.price is not None and r.quantity is not None:
            options_fills.append(Fill(
                timestamp=r.timestamp,
                symbol=r.symbol,
                side=r.side,
                quantity=Decimal(str(r.quantity)),
                price=Decimal(str(r.price)),
                commission=Decimal(str(r.commission)) if r.commission else None,
                fees=Decimal(str(r.fees)) if r.fees else None,
                broker=r.broker,
                account=r.account,
                external_trade_id=r.fill_id,
                raw_spread=r.raw_spread,
            ))

    return _compute_summary(trades, options_fills=options_fills if options_fills else None)


def _get_today_summary() -> dict:
    today = date.today().isoformat()
    fills = _get_intraday_fills(today)

    buy_qty = sum(f["quantity"] for f in fills if f["side"] == "BUY")
    sell_qty = sum(f["quantity"] for f in fills if f["side"] == "SELL")
    symbols = sorted({f["symbol"] for f in fills})
    times = [f["timestamp"] for f in fills if f["timestamp"]]

    est_trades: list[dict] = []
    try:
        trades = _get_trades(today, today)
        est_trades = trades
    except FileNotFoundError:
        pass
    except Exception as exc:
        _log(f"get_today_summary: unexpected error reading trades: {exc}", error=True)

    return {
        "date": today,
        "fill_count": len(fills),
        "estimated_trade_count": len(est_trades),
        "total_buy_qty": buy_qty,
        "total_sell_qty": sell_qty,
        "symbols_traded": symbols,
        "time_range": {"first": min(times) if times else None, "last": max(times) if times else None},
        "net_pnl": sum(t.get("net_pnl", 0) or 0 for t in est_trades) if est_trades else None,
    }


def _get_edge(tags: dict) -> list[dict]:
    if not _EDGE_TABLE_PATH.exists():
        return []
    with open(_EDGE_TABLE_PATH) as f:
        table = json.load(f)
    if isinstance(table, dict):
        entries = list(table.values()) if all(isinstance(v, dict) for v in table.values()) else [table]
    else:
        entries = table
    result = []
    for entry in entries:
        if all(str(entry.get(k, "")).lower() == str(v).lower() for k, v in tags.items()):
            result.append({k: entry.get(k) for k in ("location_tag", "direction", "expectancy", "win_rate", "n", "edge_signal") if k in entry})
    return result


def _get_bars(symbol: str, date_str: str, start_time: str | None, end_time: str | None) -> list[dict]:
    target = _parse_date(date_str)
    session = SessionLocal()
    try:
        rows = session.execute(
            text(
                "SELECT timestamp, open, high, low, close, volume "
                "FROM bars WHERE symbol = :s AND date = :d ORDER BY timestamp"
            ),
            {"s": symbol.upper(), "d": target},
        ).fetchall()
        result = []
        for row in rows:
            ts = row[0]
            if isinstance(ts, str):
                ts = datetime.fromisoformat(ts)
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=_PACIFIC)
            ts_pac = ts.astimezone(_PACIFIC)
            ts_time = ts_pac.strftime("%H:%M")
            if start_time and ts_time < start_time:
                continue
            if end_time and ts_time > end_time:
                continue
            result.append({
                "timestamp": ts_pac.isoformat(),
                "open": row[1],
                "high": row[2],
                "low": row[3],
                "close": row[4],
                "volume": row[5],
            })
        return result
    finally:
        session.close()


def _compute_intraday_pnl(date_str: str) -> dict:
    """Compute intraday P&L via FIFO matching from intraday_fills for the given date."""
    fills = _get_intraday_fills(date_str)
    target = _parse_date(date_str)

    # Group fills by symbol, preserving chronological order
    by_symbol: dict[str, list[dict]] = {}
    for f in fills:
        by_symbol.setdefault(f["symbol"], []).append(f)

    closed_trades: list[dict] = []
    open_positions: list[dict] = []

    for symbol, sym_fills in by_symbol.items():
        buys: list[tuple[int, float]] = []   # (qty, price)
        sells: list[tuple[int, float]] = []  # (qty, price)

        for f in sym_fills:
            if f["side"] == "BUY":
                buys.append((f["quantity"], f["price"]))
            else:
                sells.append((f["quantity"], f["price"]))

        # FIFO match: pair buys against sells; accumulate raw P&L, round at output
        buy_q = list(buys)
        sell_q = list(sells)

        while buy_q and sell_q:
            bqty, bprice = buy_q[0]
            sqty, sprice = sell_q[0]
            matched = min(bqty, sqty)
            pnl = (sprice - bprice) * matched   # raw, rounded only at aggregation
            closed_trades.append({"symbol": symbol, "pnl": pnl, "qty": matched})
            if bqty == matched:
                buy_q.pop(0)
            else:
                buy_q[0] = (bqty - matched, bprice)
            if sqty == matched:
                sell_q.pop(0)
            else:
                sell_q[0] = (sqty - matched, sprice)

        # Remaining unmatched fills = open position (per symbol)
        net_buy = sum(q for q, _ in buy_q)
        net_sell = sum(q for q, _ in sell_q)
        if net_buy > 0:
            avg_entry = sum(q * p for q, p in buy_q) / net_buy
            open_positions.append({"symbol": symbol, "side": "LONG", "quantity": net_buy,
                                   "avg_entry": round(avg_entry, 4)})
        elif net_sell > 0:
            avg_entry = sum(q * p for q, p in sell_q) / net_sell
            open_positions.append({"symbol": symbol, "side": "SHORT", "quantity": net_sell,
                                   "avg_entry": round(avg_entry, 4)})

    pnls = [t["pnl"] for t in closed_trades]
    winners = [p for p in pnls if p > 0]
    losers = [p for p in pnls if p < 0]

    return {
        "date": target,
        "realized_pnl": round(sum(pnls), 2),
        "trade_count": len(closed_trades),
        "win_count": len(winners),
        "loss_count": len(losers),
        "avg_winner": round(sum(winners) / len(winners), 2) if winners else 0,
        "avg_loser": round(sum(losers) / len(losers), 2) if losers else 0,
        "open_positions": open_positions,
        "fill_count": len(fills),
        "symbols": sorted(by_symbol.keys()),
    }


def _get_performance_summary(since: str, until: str) -> dict:
    since = _parse_date(since)
    until = _parse_date(until)
    trades = _get_trades(since, until)
    if not trades:
        return {"since": since, "until": until, "trade_count": 0}

    pnls = [t.get("net_pnl") or 0 for t in trades]
    winners = [p for p in pnls if p > 0]
    losers = [p for p in pnls if p < 0]

    by_date: dict[str, float] = {}
    for t in trades:
        d = (t.get("open_timestamp") or "")[:10]
        by_date[d] = by_date.get(d, 0) + (t.get("net_pnl") or 0)

    return {
        "since": since,
        "until": until,
        "trade_count": len(trades),
        "total_pnl": round(sum(pnls), 2),
        "win_rate": round(len(winners) / len(pnls), 3) if pnls else 0,
        "avg_winner": round(sum(winners) / len(winners), 2) if winners else 0,
        "avg_loser": round(sum(losers) / len(losers), 2) if losers else 0,
        "best_day": max(by_date.items(), key=lambda x: x[1]) if by_date else None,
        "worst_day": min(by_date.items(), key=lambda x: x[1]) if by_date else None,
    }


# ---------------------------------------------------------------------------
# MCP tool registry
# ---------------------------------------------------------------------------

@server.list_tools()
async def list_tools() -> list[Tool]:
    return [
        Tool(
            name="get_intraday_fills",
            description="Live intraday fills from bars.db. Timestamps converted to Pacific time.",
            inputSchema={
                "type": "object",
                "properties": {
                    "date": {"type": "string", "description": "YYYY-MM-DD or 'today'"}
                },
                "required": [],
            },
        ),
        Tool(
            name="get_trades",
            description="Completed trades from journal.xlsx trades_derived sheet. Includes P&L, tags, holding time.",
            inputSchema={
                "type": "object",
                "properties": {
                    "since": {"type": "string", "description": "Start date YYYY-MM-DD or 'today'"},
                    "until": {"type": "string", "description": "End date YYYY-MM-DD or 'today'"},
                },
                "required": ["since"],
            },
        ),
        Tool(
            name="get_today_summary",
            description="Combined summary of today's fills and trades: fill count, trade count, P&L, symbols, time range.",
            inputSchema={"type": "object", "properties": {}, "required": []},
        ),
        Tool(
            name="get_edge",
            description="Edge table entries filtered by tags (location_tag, direction, etc.). Returns expectancy, win_rate, n.",
            inputSchema={
                "type": "object",
                "properties": {
                    "tags": {"type": "object", "description": "Tag filters e.g. {\"location_tag\": \"vwap\", \"direction\": \"LONG\"}"}
                },
                "required": ["tags"],
            },
        ),
        Tool(
            name="get_bars",
            description="1-minute OHLCV bars from bars.db. Times in Pacific.",
            inputSchema={
                "type": "object",
                "properties": {
                    "symbol": {"type": "string"},
                    "date": {"type": "string", "description": "YYYY-MM-DD or 'today'"},
                    "start_time": {"type": "string", "description": "HH:MM Pacific filter (optional)"},
                    "end_time": {"type": "string", "description": "HH:MM Pacific filter (optional)"},
                },
                "required": ["symbol", "date"],
            },
        ),
        Tool(
            name="get_intraday_pnl",
            description="Live intraday P&L computed via FIFO from today's fills in bars.db. "
                        "Returns realized P&L, open position, trade count, win/loss breakdown.",
            inputSchema={
                "type": "object",
                "properties": {
                    "date": {"type": "string", "description": "YYYY-MM-DD or 'today'"}
                },
                "required": [],
            },
        ),
        Tool(
            name="get_performance_summary",
            description="Aggregate performance stats over a date range: total P&L, win rate, avg winner/loser, best/worst day.",
            inputSchema={
                "type": "object",
                "properties": {
                    "since": {"type": "string", "description": "Start date YYYY-MM-DD or 'today'"},
                    "until": {"type": "string", "description": "End date YYYY-MM-DD or 'today'"},
                },
                "required": ["since"],
            },
        ),
        Tool(
            name="get_fills",
            description="Canonical fills from the SQLite fills table for a specific date. Returns fill_id, symbol, side, qty, price, commissions.",
            inputSchema={
                "type": "object",
                "properties": {
                    "date": {"type": "string", "description": "YYYY-MM-DD or 'today'"},
                    "stock_only": {"type": "boolean", "description": "Filter to STOCK spread only (default false)"},
                },
                "required": ["date"],
            },
        ),
        Tool(
            name="get_summary",
            description="All-time dashboard metrics from SQLite: total trades, net P/L, win rate, monthly/yearly P/L, biggest loss/gain days, first-5-min vs rest-of-day breakdown, options summary.",
            inputSchema={"type": "object", "properties": {}, "required": []},
        ),
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[TextContent]:
    if is_kill_switch_active():
        _log(f"kill switch active — blocking tool call: {name}", error=True)
        _audit(name, arguments, 0)
        return _kill_switch_error()

    try:
        if name == "get_intraday_fills":
            result = _get_intraday_fills(arguments.get("date", "today"))
            _audit(name, arguments, len(result))
            return [TextContent(type="text", text=json.dumps(result, indent=2, default=str))]

        elif name == "get_trades":
            result = _get_trades(arguments["since"], arguments.get("until", "today"))
            _audit(name, arguments, len(result))
            return [TextContent(type="text", text=json.dumps(result, indent=2, default=str))]

        elif name == "get_today_summary":
            result = _get_today_summary()
            _audit(name, arguments, 1)
            return [TextContent(type="text", text=json.dumps(result, indent=2, default=str))]

        elif name == "get_edge":
            result = _get_edge(arguments.get("tags", {}))
            _audit(name, arguments, len(result))
            return [TextContent(type="text", text=json.dumps(result, indent=2, default=str))]

        elif name == "get_bars":
            result = _get_bars(
                arguments["symbol"],
                arguments.get("date", "today"),
                arguments.get("start_time"),
                arguments.get("end_time"),
            )
            _audit(name, arguments, len(result))
            return [TextContent(type="text", text=json.dumps(result, indent=2, default=str))]

        elif name == "get_intraday_pnl":
            result = _compute_intraday_pnl(arguments.get("date", "today"))
            _audit(name, arguments, result["trade_count"])
            return [TextContent(type="text", text=json.dumps(result, indent=2, default=str))]

        elif name == "get_performance_summary":
            result = _get_performance_summary(arguments["since"], arguments.get("until", "today"))
            _audit(name, arguments, 1)
            return [TextContent(type="text", text=json.dumps(result, indent=2, default=str))]

        elif name == "get_fills":
            result = _get_fills_db(
                arguments.get("date", "today"),
                stock_only=arguments.get("stock_only", False),
            )
            _audit(name, arguments, len(result))
            return [TextContent(type="text", text=json.dumps(result, indent=2, default=str))]

        elif name == "get_summary":
            result = _get_summary_data()
            _audit(name, arguments, 1)
            return [TextContent(type="text", text=json.dumps(result, indent=2, default=str))]

        else:
            _audit(name, arguments, 0)
            return [TextContent(type="text", text=f"ERROR: unknown tool '{name}'")]

    except Exception as exc:
        _log(f"tool {name} failed: {exc}", error=True)
        _audit(name, arguments, 0)
        return [TextContent(type="text", text=f"ERROR: {exc}")]


async def main() -> None:
    _log("Journal MCP server starting...")
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
