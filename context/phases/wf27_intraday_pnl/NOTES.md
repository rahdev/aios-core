# WF27 — Intraday P&L: MCP Tool + Telegram /status

## Goal

Two deliverables that share the same FIFO core:

1. **`get_intraday_pnl` MCP tool** — Claude on Mini can answer "how am I doing
   today?" with realized P&L, open position, trade count, win rate.

2. **`scripts/telegram_bot.py`** — Telegram bot that listens for `/status`
   and replies with the same intraday scorecard, without needing Claude or
   Mini SSH access.

---

## Part 1 — `get_intraday_pnl` MCP Tool

### Add to `scripts/journal_mcp_server.py`

**New function: `_compute_intraday_pnl(date_str: str) -> dict`**

Reads `intraday_fills` for the given date and runs a simple FIFO match:

```python
def _compute_intraday_pnl(date_str: str) -> dict:
    fills = _get_intraday_fills(date_str)
    # separate by symbol, run FIFO match per symbol
    # ...
    return {
        "date": date_str,
        "realized_pnl": round(realized, 2),
        "trade_count": len(closed_trades),
        "win_count": wins,
        "loss_count": losses,
        "avg_winner": round(avg_winner, 2),
        "avg_loser": round(avg_loser, 2),
        "open_position": {
            "symbol": sym,        # None if flat
            "side": "LONG"|"SHORT"|None,
            "quantity": qty,
            "avg_entry": price,
        },
        "fill_count": len(fills),
        "symbols": sorted({f["symbol"] for f in fills}),
    }
```

**FIFO matching logic:**
- Group fills by symbol
- Within each symbol: match BUY fills against SELL fills in chronological order
- Each matched pair = one closed trade; P&L = (sell_price - buy_price) * qty
  (flip sign for short trades: SELL first, then BUY to close)
- Remaining unmatched fills = open position

**Register as MCP tool:**

```python
Tool(
    name="get_intraday_pnl",
    description="Live intraday P&L computed via FIFO from today's fills in bars.db. "
                "Returns realized P&L, open position, trade count, win rate.",
    inputSchema={
        "type": "object",
        "properties": {
            "date": {"type": "string", "description": "YYYY-MM-DD or 'today'"}
        },
        "required": [],
    },
)
```

**Example response:**
```json
{
  "date": "2026-04-29",
  "realized_pnl": 340.00,
  "trade_count": 12,
  "win_count": 8,
  "loss_count": 4,
  "avg_winner": 62.50,
  "avg_loser": -28.00,
  "open_position": {
    "symbol": "TSLA",
    "side": "LONG",
    "quantity": 200,
    "avg_entry": 371.20
  },
  "fill_count": 130,
  "symbols": ["TSLA"]
}
```

---

## Part 2 — `scripts/telegram_bot.py`

A lightweight polling bot. No webhook, no heavy framework — just `requests`
long-polling the Telegram `getUpdates` endpoint with a 30-second timeout per
request. Telegram holds the connection open until a message arrives or the
timeout elapses — no busy-spinning.

### Commands

**`/status`** — intraday scorecard

```
📊 Intraday Status — 10:31 PT

P&L: +$340.00
Trades: 12  (8W / 4L)
Avg W: +$62  |  Avg L: -$28

Open: TSLA LONG 200sh @ $371.20

Fills: 130  (TSLA)
```

**`/help`** — list available commands

**`/kills`** — check if STOP_TRADING kill switch is active

### Implementation

```python
#!/usr/bin/env python3
"""Telegram bot for intraday status queries (WF27).

Commands:
  /status  — intraday P&L scorecard from bars.db
  /kills   — kill switch status
  /help    — command list

Runs as a launchd daemon on Mac Mini. Uses Telegram long-polling (no webhook).
Kill switch: if config/STOP_TRADING exists, /status returns error message.
"""

import os, sys, time, requests
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from dotenv import load_dotenv
load_dotenv()

from core_os.safety.kill_switch import is_kill_switch_active

# Import the shared FIFO logic from journal_mcp_server
from scripts.journal_mcp_server import _compute_intraday_pnl

_PACIFIC = ZoneInfo("America/Los_Angeles")
POLL_TIMEOUT = 30   # long-poll timeout in seconds
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
```

**Long-polling loop:**
```python
offset = None
while True:
    updates = get_updates(offset, timeout=POLL_TIMEOUT)
    for update in updates:
        offset = update["update_id"] + 1
        handle_update(update)
```

**`handle_update`** — parse `message.text`, match command, build reply, send.

**Security:** Only respond to messages from `TELEGRAM_CHAT_ID`. Ignore all other
senders silently (log the attempt).

### Shared FIFO logic

`_compute_intraday_pnl()` is defined in `journal_mcp_server.py` and imported
by `telegram_bot.py`. Both callers use the same function — no duplication.

### launchd plist

`config/com.raheem.agentos.telegram_bot.plist.template` — same pattern as
other daemons. `KeepAlive: true`, stdout/stderr to `/tmp/telegram_bot.log`.

---

## Files

### New
- `scripts/telegram_bot.py`
- `config/com.raheem.agentos.telegram_bot.plist.template`

### Modified
- `scripts/journal_mcp_server.py` — add `_compute_intraday_pnl()` + `get_intraday_pnl` tool
- `context/project_status.md` — WF27 phase + architecture section
- Career docs

---

## Tests

**`tests/scripts/test_journal_mcp_server.py`** — add `TestGetIntradayPnl`:
- FIFO matches correctly: 2 BUYs + 2 SELLs → 2 closed trades with correct P&L
- Short trade: SELL then BUY → correct P&L sign
- Open position: unmatched BUY → open_position populated
- Flat: equal buys/sells → open_position is None
- Empty fills → all zeros, no open position
- Kill switch blocks tool call

**`tests/scripts/test_telegram_bot.py`** — unit tests:
- `_format_status()` formats correctly for green/red/flat day
- `_format_status()` handles open position correctly
- `_format_status()` handles no fills (pre-market)
- `_handle_command()` returns kill switch message when STOP_TRADING active
- Unknown sender is silently ignored (no reply)

---

## Acceptance Criteria

- [ ] `get_intraday_pnl` MCP tool returns correct FIFO P&L for a day with
      mixed BUY/SELL fills (verified via test with in-memory SQLite)
- [ ] Open position is correctly identified when fills are unbalanced
- [ ] Short trades produce correct P&L sign (negative spread = loss on long,
      positive spread = loss on short)
- [ ] Telegram `/status` replies with scorecard matching MCP output
- [ ] `/status` blocked with error message when kill switch active
- [ ] Only responds to configured CHAT_ID — other senders ignored
- [ ] launchd plist template included
- [ ] All tests pass (`pytest -q`)

---

## Out of Scope

- Unrealized P&L (would require live quote feed)
- Multi-day P&L (use `/daily_update` + MCP `get_performance_summary`)
- Telegram webhook (Mini is behind NAT; polling is correct approach)
- Authentication beyond CHAT_ID filtering
