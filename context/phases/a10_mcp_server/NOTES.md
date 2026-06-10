# A10 — MCP Server for Journal Workbook

## Goal

Expose trading data to Claude via the Model Context Protocol (MCP) so Claude can
answer questions directly in conversation — no script runs, no file reads, no
context-burning data dumps.

Primary use cases:
- "How am I trading today?" — queries `intraday_fills` (A9) in real-time
- "What's my P&L this week?" — queries `trades_derived` from journal
- "What's my edge on VWAP longs in mid_day?" — queries edge table
- "Show me today's fills" — queries `intraday_fills` with Pacific time conversion

The MCP server runs on **Mac Mini** as a production process alongside all other
daemons. Claude Code is used on Mini (via SSH) during trading hours to query
live data with zero lag — no rsync, no stale data. It reads `data/bars.db` and
`data/output/journal.xlsx` directly from Mini's local filesystem.

---

## MCP Primer

MCP servers expose **tools** that Claude can call, exactly like any other tool.
The server communicates over stdio (no HTTP, no Docker). Claude Code connects via
`~/.claude/claude_desktop_config.json` (or `~/.claude/mcp.json` depending on version).

Example config entry:
```json
{
  "mcpServers": {
    "journal": {
      "command": "/path/to/.venv/bin/python",
      "args": ["/path/to/scripts/journal_mcp_server.py"]
    }
  }
}
```

When Claude Code starts, it launches the MCP server process and keeps it alive
for the session. No ports, no Docker, no daemon management needed.

---

## Scope

### New file: `scripts/journal_mcp_server.py`

MCP server exposing the following tools:

**`get_intraday_fills(date: str = "today")`**
- Reads `intraday_fills` table from `data/bars.db`
- Returns list of fills with timestamps converted to Pacific time
- Default: today's date
- Use case: "How many fills do I have so far today?"

**`get_trades(since: str, until: str = "today")`**
- Reads `trades_derived` sheet from `data/output/journal.xlsx`
- Filters by `open_timestamp` date range
- Returns: symbol, direction, open_ts (Pacific), close_ts (Pacific), net_pnl,
  quantity, holding_minutes, tags (decision_quality, location_tag, setup_tag, etc.)
- Use case: "What's my P&L this week?", "Show me my losing trades this month"

**`get_today_summary()`**
- Combines `intraday_fills` (live) + `trades_derived` (EOD, if available)
- Returns: fill count, estimated trade count (distinct timestamps), total buy qty,
  total sell qty, symbols traded, time range of activity
- Use case: "How am I doing today?"

**`get_edge(tags: dict)`**
- Reads `artifacts/edge_table/edge_table.json`
- Accepts tag filters: `{"location_tag": "vwap", "direction": "LONG"}`
- Returns matching edge entries: expectancy, win_rate, n, edge_signal
- Use case: "What's my edge on VWAP longs?"

**`get_bars(symbol: str, date: str, start_time: str = None, end_time: str = None)`**
- Reads `bars` table from `data/bars.db`
- Returns 1-min OHLCV bars for symbol on date, optionally filtered by time window
- Times in Pacific (converted from stored UTC)
- Use case: "Show me TSLA bars from 6:30 to 7:00 today"

**`get_performance_summary(since: str, until: str = "today")`**
- Reads `trades_derived` sheet
- Computes: total P&L, trade count, win rate, avg winner, avg loser, best/worst day
- Use case: "What's my performance this month?"

### MCP server implementation

Use the `mcp` Python package (Anthropic's official SDK):

```python
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import Tool, TextContent

server = Server("journal")

@server.list_tools()
async def list_tools() -> list[Tool]:
    return [...]

@server.call_tool()
async def call_tool(name: str, arguments: dict):
    ...

async def main():
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())
```

### Data access patterns

- **`intraday_fills`** — SQLAlchemy query on `data/bars.db` (same engine as A9)
- **`bars`** — SQLAlchemy query on `data/bars.db`
- **`trades_derived`** — `pandas.read_excel("data/output/journal.xlsx", sheet_name="trades_derived")`
- **`edge_table`** — `json.load(open("artifacts/edge_table/edge_table.json"))`

All reads are read-only. The MCP server never writes to any data source.

### Timezone handling

This codebase uses mixed timestamp storage conventions:
- **`intraday_fills.timestamp`** — UTC-aware (fills daemon writes with `tzinfo=timezone.utc`).
  Convert to Pacific with `astimezone(_PACIFIC)`.
- **`bars.timestamp`** — naive Pacific (migration scripts subtract `timedelta(hours=8)` before
  storing; no tzinfo). Localize with `replace(tzinfo=_PACIFIC)` — do NOT treat as UTC.
- **`trades_derived` timestamps** — UTC-aware (FIFO engine inherits from fill timestamps which
  are UTC-aware per `fill_mapper.py`). Convert to Pacific with `astimezone(_PACIFIC)`.

All MCP tool responses present times in Pacific time.
Claude should never have to think about UTC offsets.

### New file: `config/mcp_settings_template.json`

Template showing how to wire the MCP server into Claude Code:

```json
{
  "mcpServers": {
    "journal": {
      "command": "__VENV_PYTHON__",
      "args": ["__REPO_ROOT__/scripts/journal_mcp_server.py"],
      "env": {
        "PYTHONUNBUFFERED": "1"
      }
    }
  }
}
```

Installation: copy relevant section into `~/.claude/claude_desktop_config.json`
(MacBook) or wherever Claude Code reads MCP config on the active machine.

---

## A-track requirements

- **Kill switch** — check `config/STOP_TRADING` at server startup; if active,
  refuse all tool calls with a clear error message (do not crash — return error
  text so Claude can report it gracefully)
- **Schema gate** — not applicable (reads from internal DB/files, not external APIs)
- **Input snapshot** — not applicable (read-only, no external data fetched)
- **Audit events** — emit one audit event per tool call via `core_os.audit.AuditLogger`:
  `{"step": "mcp_tool_call", "tool": name, "args": arguments, "rows_returned": N}`

---

## Dependencies

Add to `pyproject.toml` or `requirements.txt`:
```
mcp>=1.0.0
```

Check if already installed:
```bash
python -c "import mcp; print(mcp.__version__)"
```

---

## Tests

**`tests/scripts/test_journal_mcp_server.py`**

- `TestGetIntradayFills` — returns correct fills from in-memory SQLite; timestamps
  converted to Pacific; empty result for date with no fills
- `TestGetTrades` — filters by date range correctly; returns expected columns
- `TestGetEdge` — filters edge table by tag dict; returns correct expectancy/win_rate
- `TestGetPerformanceSummary` — computes correct totals, win rate, best/worst day
- `TestKillSwitch` — tool calls return error when `config/STOP_TRADING` exists

---

## Commit plan

1. `pyproject.toml` — add `mcp` dependency
2. `scripts/journal_mcp_server.py` — MCP server with all 6 tools
3. `config/mcp_settings_template.json` — installation template
4. Tests
5. `context/project_status.md` — mark A10 COMPLETE, update architecture section
6. Career docs

---

## Installation (post-merge, on Mac Mini)

```bash
# Install mcp package
source .venv/bin/activate && pip install mcp

# Add to Claude Code MCP config on Mini
# Edit ~/.claude/claude_desktop_config.json and add the journal server entry
# Replace __VENV_PYTHON__ and __REPO_ROOT__ with actual paths

# Test the server starts correctly
python scripts/journal_mcp_server.py
# Should print: Journal MCP server starting...
# Ctrl-C to exit
```

Mini runs the MCP server. During trading hours, SSH into Mini and run Claude Code
there — Claude connects to the local MCP server and queries live `intraday_fills`
and `bars.db` with zero lag. No rsync needed for intraday queries.

---

## Out of scope

- Writing or modifying any data source
- Real-time bar streaming (bars are fetched on-demand from existing SQLite)
- Authentication (local stdio, no network exposure)
- Multiple journal workbooks
