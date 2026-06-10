# A9 — Intraday Fills Daemon

## Goal

Poll the Schwab transactions endpoint every 60 seconds during market hours
(6:25–13:05 Pacific) and persist new fills to a new `intraday_fills` SQLite
table in `data/bars.db`. Fills are available intraday for A10 MCP queries
("how am I trading today?") without touching `journal.xlsx` during the trading
session.

At end of day, the existing daily pipeline (`schwab_fetch_fills.py` →
`run_daily_update.py`) continues to write the canonical fills into the Excel
journal — A9 is supplementary (intraday cache), not a replacement.

---

## Scope

### New files

**`scripts/fills_daemon.py`** — polling daemon
- Loads `.env`, validates kill switch (`config/STOP_TRADING`)
- Polls `api.get_transactions()` for today's date every 60 seconds
- Maps each transaction to a `Fill` via `map_schwab_transaction_to_fill()`
- Upserts into `intraday_fills` table on `external_trade_id` (idempotent)
- Saves raw API response as input snapshot to
  `artifacts/intraday_fills/YYYY-MM-DD/HHMMSS_raw.json` before any mapping
- Validates raw response against `schemas/schwab_transactions.json` — any
  validation failure → logs error + skips that poll cycle (does NOT crash daemon)
- Emits audit event via `core_os/` for each upsert batch
- Runs until `END_TIME` (13:05 Pacific) then exits 0
- `_log()` helper with `[fills_daemon] HH:MM:SS` prefix throughout

**`config/launchd/com.raheem.agentos.fills_daemon.plist.template`** — launchd
- Fires 6:25 AM Mon–Fri (same pattern as `setup_detector.plist.template`)
- Uses `caffeinate -i` to prevent idle sleep
- Logs to `artifacts/logs/fills_daemon_launchd.log` and `.error.log`
- `PYTHONUNBUFFERED=1`, no `RunAtLoad`, no `KeepAlive`

### New SQLAlchemy model

Add `IntradayFill` to `core_os/db/models.py`:

```python
class IntradayFill(Base):
    """A fill captured intraday by the fills daemon (A9). Not the journal."""

    __tablename__ = "intraday_fills"

    id                = Column(Integer, primary_key=True, autoincrement=True)
    date              = Column(String,  nullable=False)   # YYYY-MM-DD
    external_trade_id = Column(String,  nullable=False)   # schwab_<activityId>
    timestamp         = Column(DateTime, nullable=False)  # UTC-aware
    symbol            = Column(String,  nullable=False)
    side              = Column(String,  nullable=False)   # BUY|SELL
    quantity          = Column(Integer, nullable=False)
    price             = Column(Float,   nullable=False)
    account           = Column(String,  nullable=True)
    fetched_at        = Column(DateTime, nullable=False)  # UTC when row was written

    __table_args__ = (
        UniqueConstraint("external_trade_id", name="uq_intraday_fill_ext_id"),
    )
```

### New Alembic migration

`alembic/versions/<hash>_add_intraday_fills_table.py` — creates `intraday_fills`

### New JSON schema

`schemas/schwab_transactions.json` — validates list of Schwab transaction dicts
returned by `api.get_transactions()`. Required top-level keys per item:
`activityId`, `time`, `type`, `netAmount`, `transferItems`.

### Modified files

- `core_os/db/models.py` — add `IntradayFill` model (import `Boolean` if needed)
- `alembic/versions/` — new migration file

---

## Daemon design

```python
MARKET_OPEN  = time(6, 25)   # Pacific
MARKET_CLOSE = time(13, 5)   # Pacific
POLL_INTERVAL = 60            # seconds
TZ = ZoneInfo("America/Los_Angeles")

def main() -> None:
    load_dotenv()
    _check_kill_switch()         # abort if config/STOP_TRADING exists
    _log("fills_daemon starting")
    oauth = SchwabOAuthClient.from_env()
    api   = SchwabApiClient(oauth)
    account_hash = api.get_account_hash()

    while True:
        now_pacific = datetime.now(TZ)
        if now_pacific.time() > MARKET_CLOSE:
            _log("Market closed — exiting")
            break
        if now_pacific.time() >= MARKET_OPEN:
            _poll(api, account_hash, now_pacific.date())
        time.sleep(POLL_INTERVAL)
```

`_poll()` steps:
1. Fetch transactions for today via `api.get_transactions(..., types="TRADE")`
2. Save raw JSON to `artifacts/intraday_fills/YYYY-MM-DD/HHMMSS_raw.json`
3. Validate raw list against `schemas/schwab_transactions.json` — skip cycle on failure
4. Map each item to `Fill` via `map_schwab_transaction_to_fill()`; log `MappingError` + continue
5. Upsert `IntradayFill` rows (INSERT OR IGNORE on `external_trade_id`)
6. Emit audit event: `{"step": "intraday_fill_upsert", "date": ..., "added": N, "skipped": N}`
7. `_log(f"Poll complete: {added} new, {skipped} duplicates")`

---

## A-track requirements

- **Kill switch** — `_check_kill_switch()` called at startup; if `config/STOP_TRADING`
  exists, log + `sys.exit(0)` immediately.
- **Schema gate** — raw Schwab response validated against
  `schemas/schwab_transactions.json` before any field access. Validation failure
  → log error + skip poll cycle; daemon continues running.
- **Input snapshot** — raw JSON saved to `artifacts/intraday_fills/` before mapping.
  The filename encodes the fetch timestamp for deterministic replay.
- **Audit events** — each poll cycle emits an append-only event via `core_os/`
  including step name, input snapshot path, fill count, timestamp.

---

## Tests

**`tests/scripts/test_fills_daemon.py`**

- `TestKillSwitch` — daemon exits 0 immediately when `config/STOP_TRADING` exists
- `TestUpsertIdempotent` — calling `_upsert_fills()` twice with same fills adds 0 rows
  on second call (SQLite unique constraint)
- `TestSchemaValidation` — invalid transaction dict (missing `activityId`) raises
  validation error and is skipped; valid dicts pass
- `TestInputSnapshot` — `_save_snapshot()` writes JSON to correct path

**`tests/core_os/db/test_intraday_fill_model.py`**

- Confirms `IntradayFill` table columns and `UniqueConstraint` via SQLAlchemy
  `inspect()` (same pattern as existing bar/alert model tests)

---

## Commit plan

1. `core_os/db/models.py` — add `IntradayFill`; Alembic migration
2. `schemas/schwab_transactions.json` — new schema
3. `scripts/fills_daemon.py` — daemon implementation
4. `config/launchd/com.raheem.agentos.fills_daemon.plist.template`
5. Tests
6. `context/project_status.md` — mark A9 COMPLETE, update architecture section
7. Career docs

---

## Out of scope

- Writing fills back into `journal.xlsx` — that remains the daily pipeline's job
- FIFO trade derivation intraday — A10 MCP reads `intraday_fills` for raw fills;
  trade grouping happens at EOD via `run_daily_update.py`
- Tagging intraday fills — A6 tagging runs at EOD on journal data
- `--symbol` filtering — fetch all fills for the account, not symbol-specific
- Background daemon management (restart on crash) — launchd handles this

---

## Installation (post-PR, on Mac Mini)

```bash
# Run Alembic migration
alembic upgrade head

# Install launchd plist
cp config/launchd/com.raheem.agentos.fills_daemon.plist.template \
   ~/Library/LaunchAgents/com.raheem.agentos.fills_daemon.plist
# Edit __VENV_PYTHON__ and __REPO_ROOT__ placeholders

launchctl load ~/Library/LaunchAgents/com.raheem.agentos.fills_daemon.plist
```
