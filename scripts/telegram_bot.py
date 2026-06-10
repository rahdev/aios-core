#!/usr/bin/env python3
"""Telegram bot for intraday status queries (WF27).

Commands:
  /status  — intraday P&L scorecard from bars.db (FIFO)
  /kills   — kill switch status
  /help    — command list

Uses Telegram long-polling (no webhook, no inbound ports needed).
Only responds to messages from TELEGRAM_CHAT_ID — all other senders ignored.

Kill switch: if config/STOP_TRADING exists, /status returns an error message.

Usage:
    python scripts/telegram_bot.py
    python scripts/telegram_bot.py --dry-run   (prints replies to stdout, no Telegram)

Runs as a launchd daemon on Mac Mini (KeepAlive=true).
"""

import argparse
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from dotenv import load_dotenv

load_dotenv()

import requests

from core_os.audit.audit_log import AuditLogger
from core_os.safety.kill_switch import is_kill_switch_active
from scripts.journal_mcp_server import _compute_intraday_pnl

_PACIFIC = ZoneInfo("America/Los_Angeles")
POLL_TIMEOUT = 30   # seconds; Telegram holds connection open waiting for messages
RETRY_SLEEP = 5     # seconds to wait after a network error before retrying


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[telegram_bot] {ts} {msg}"
    print(line, file=sys.stderr if error else sys.stdout, flush=True)


def _bot_token() -> str:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    if not token:
        _log("TELEGRAM_BOT_TOKEN not set", error=True)
        sys.exit(1)
    return token


def _chat_id() -> str:
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "")
    if not chat_id:
        _log("TELEGRAM_CHAT_ID not set", error=True)
        sys.exit(1)
    return chat_id


def _send_message(token: str, chat_id: str, text: str) -> None:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        resp = requests.post(url, json={"chat_id": chat_id, "text": text}, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        if not data.get("ok", False):
            _log(f"Telegram sendMessage failed: {data.get('description', 'unknown error')}", error=True)
    except Exception as exc:
        _log(f"Failed to send Telegram message: {exc}", error=True)


def _get_updates(token: str, offset: int | None) -> list[dict]:
    url = f"https://api.telegram.org/bot{token}/getUpdates"
    params: dict = {"timeout": POLL_TIMEOUT}
    if offset is not None:
        params["offset"] = offset
    resp = requests.get(url, params=params, timeout=POLL_TIMEOUT + 10)
    resp.raise_for_status()
    data = resp.json()
    if not data.get("ok", False):
        _log(f"Telegram getUpdates error {data.get('error_code', '?')}: {data.get('description', 'unknown')}", error=True)
        return []
    result = data.get("result", [])
    if not isinstance(result, list):
        _log("Telegram getUpdates returned non-list result", error=True)
        return []
    return result


def _format_status(pnl_data: dict) -> str:
    now_pt = datetime.now(_PACIFIC).strftime("%H:%M PT")
    realized = pnl_data["realized_pnl"]
    trades = pnl_data["trade_count"]
    wins = pnl_data["win_count"]
    losses = pnl_data["loss_count"]
    avg_w = pnl_data["avg_winner"]
    avg_l = pnl_data["avg_loser"]
    fills = pnl_data["fill_count"]
    symbols = ", ".join(pnl_data["symbols"]) if pnl_data["symbols"] else "—"
    open_positions = pnl_data.get("open_positions", [])

    def _fmt(val: float) -> str:
        return f"+${val:.2f}" if val >= 0 else f"-${abs(val):.2f}"

    lines = [
        f"📊 Intraday Status — {now_pt}",
        "",
        f"P&L: {_fmt(realized)}",
        f"Trades: {trades}  ({wins}W / {losses}L)",
    ]
    if trades > 0:
        lines.append(f"Avg W: {_fmt(avg_w)}  |  Avg L: {_fmt(avg_l)}")
    if open_positions:
        lines.append("")
        for op in open_positions:
            lines.append(
                f"Open: {op['symbol']} {op['side']} {op['quantity']}sh @ ${op['avg_entry']:.2f}"
            )
    else:
        lines.append("Open: flat")
    lines += ["", f"Fills: {fills}  ({symbols})"]
    return "\n".join(lines)


def _handle_command(text: str) -> str:
    cmd = text.strip().split()[0].lower().split("@")[0]

    if cmd == "/status":
        if is_kill_switch_active():
            return "⛔ Kill switch active (STOP_TRADING). Status unavailable."
        try:
            data = _compute_intraday_pnl("today")
            return _format_status(data)
        except Exception as exc:
            _log(f"/status error: {exc}", error=True)
            return f"❌ Error computing status: {exc}"

    elif cmd == "/kills":
        if is_kill_switch_active():
            return "⛔ Kill switch is ACTIVE (config/STOP_TRADING exists)."
        return "✅ Kill switch is inactive. Trading allowed."

    elif cmd == "/help":
        return (
            "Available commands:\n"
            "/status — intraday P&L scorecard\n"
            "/kills  — kill switch status\n"
            "/help   — this message"
        )

    return f"Unknown command: {cmd}\nType /help for available commands."


def _run_loop(token: str, chat_id: str, dry_run: bool) -> None:
    _log("Polling for Telegram updates...")
    audit = AuditLogger(domain="trading", run_date=datetime.now().strftime("%Y-%m-%d"))

    # Drain any backlog accumulated while the bot was offline so we don't
    # fire a burst of stale replies on startup.
    offset: int | None = None
    try:
        startup_updates = _get_updates(token, None)
        if startup_updates:
            offset = startup_updates[-1]["update_id"] + 1
            _log(f"Skipped {len(startup_updates)} pending update(s) on startup")
    except Exception as exc:
        _log(f"Startup offset sync error: {exc} — continuing", error=True)

    while True:
        try:
            updates = _get_updates(token, offset)
        except Exception as exc:
            _log(f"getUpdates error: {exc} — retrying in {RETRY_SLEEP}s", error=True)
            time.sleep(RETRY_SLEEP)
            continue

        for update in updates:
            offset = update["update_id"] + 1
            msg = update.get("message") or update.get("edited_message")
            if not msg:
                continue

            sender_id = str(msg.get("chat", {}).get("id", ""))
            text = msg.get("text", "").strip()

            if sender_id != chat_id:
                _log(f"Ignored message from unknown sender: {sender_id}")
                continue

            if not text.startswith("/"):
                continue

            _log(f"Command received: {text!r}")
            reply = _handle_command(text)
            audit.log("telegram_command", {"command": text.split()[0], "dry_run": dry_run})

            if dry_run:
                _log(f"[DRY RUN] Reply:\n{reply}")
            else:
                _send_message(token, chat_id, reply)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Telegram bot for intraday status queries.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print replies to stdout instead of sending to Telegram")
    return parser


def main() -> None:
    args = _build_parser().parse_args()

    if is_kill_switch_active():
        _log("Kill switch active — /status will be unavailable; /kills and /help still work")

    token = _bot_token()
    chat_id = _chat_id()

    _log("telegram_bot starting" + (" [DRY RUN]" if args.dry_run else ""))
    _run_loop(token, chat_id, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
