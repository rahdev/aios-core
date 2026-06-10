# Phase A11 — Journal SQLite Migration

## Objective

Migrate `journal.xlsx` fills and trades data to SQLite (`bars.db`), replacing openpyxl
throughout the pipeline. The dashboard tab is replaced by a `get_summary` MCP tool that
returns identical metrics on demand.

## Why

- `xlsx` blocks actual-vs-alert joins (canonical fills are in xlsx; alerts/intraday fills are in SQLite)
- Single-file xlsx cannot be accessed concurrently across machines
- SQLAlchemy queries are faster than pandas+openpyxl full-file reads at scale
- A10 MCP usage patterns confirm the access patterns — now safe to migrate

## Schema

### `fills` table (append-only, fill_id is the dedup key)

Columns: id (PK autoincrement), fill_id (String UNIQUE NOT NULL), date (String YYYY-MM-DD),
timestamp (DateTime UTC-aware), symbol, side (BUY|SELL), quantity (Float), price (Float),
commission (Float nullable), fees (Float nullable), broker (String nullable),
account (String nullable), order_id (String nullable), raw_spread (String nullable).

fill_id is the existing SHA-256 content hash used in fills_clean. It is the primary dedup
key — inserting a duplicate fill_id must be a no-op (ON CONFLICT IGNORE or IntegrityError skip).

### `trades` table (clear-and-rewrite per date on re-derivation)

Columns: id (PK autoincrement), trade_id (String UNIQUE NOT NULL), date (String YYYY-MM-DD,
from open_timestamp), symbol, direction (LONG|SHORT), open_timestamp (DateTime),
close_timestamp (DateTime), total_quantity (Float), avg_entry_price (Float),
avg_exit_price (Float), gross_pnl (Float), total_commission (Float), total_fees (Float),
net_pnl (Float), holding_minutes (Integer), max_abs_position (Float),
entry_fill_ids (String — JSON array), exit_fill_ids (String — JSON array),
auction_state, setup_tag, trade_allowed, location_tag, market_state, acceptance_type
(all String NOT NULL), setup_quality (Integer NOT NULL), vwap_condition, entry_type,
decision_quality (all String NOT NULL), mae (Float), mfe (Float), vwap_at_entry (Float),
execution_quality (String nullable — MANUAL, never overwritten by pipeline),
mistake_tag (String nullable — MANUAL, never overwritten by pipeline).

## Manual Field Preservation (Critical Invariant)

`execution_quality` and `mistake_tag` are manual fields. They must survive re-derivation:

1. Before deleting trades for a date, snapshot: `{trade_id: (execution_quality, mistake_tag)}`
2. After inserting new derived trades, restore manual fields for matching trade_ids via UPDATE
3. trade_id is stable (SHA-256 of fill_ids) — same fills produce same trade_id

## Precision Constraints

- ROUND_HALF_UP must be preserved: store values as-is from Trade objects (already rounded)
- UTC storage, Pacific display (same as existing bars.db convention)
- fill_id occurrence-count tiebreaker for same-content partial fills must be preserved in migration

## Implementation Phases

### Phase 1: Schema + ORM (no behavior change)

1. Add `FillRecord` and `TradeRecord` ORM models to `core_os/db/models.py`
   (use FillRecord/TradeRecord to avoid collision with domain Fill/Trade dataclasses)
2. Add Alembic migration for `fills` and `trades` tables
3. Write `scripts/migrate_journal_to_sqlite.py` — one-time idempotent script:
   - Read fills_clean sheet from journal.xlsx → insert into fills table (skip on fill_id conflict)
   - Read trades_derived sheet → insert into trades table (skip on trade_id conflict)
   - Preserve execution_quality and mistake_tag from xlsx during migration
   - Log counts: inserted, skipped

### Phase 2: Writers → SQLite

4. `adapters/broker/tos/import_to_excel.py` — add `write_fills_to_db(fills)` function that
   writes canonical Fill objects to the SQLite `fills` table. Keep xlsx write intact for now
   (dual-write: SQLite + xlsx). Caller: `scripts/journal_derive_trades.py` or import entrypoints.

5. `adapters/broker/tos/trade_export.py` — add `export_trades_to_db(trades, date)` function:
   - Snapshot manual fields for the date
   - DELETE trades WHERE date = date
   - INSERT all new trades
   - Restore manual fields via UPDATE
   Keep `export_trades()` (xlsx write) intact for dual-write during transition.

6. `scripts/schwab_fetch_fills.py` — after writing to xlsx, also call `write_fills_to_db`

### Phase 3: Readers → SQLite

7. `adapters/broker/tos/fill_reader.py` — add `read_fills_from_db(date=None)` function
   returning list of Fill domain objects from the fills table. date=None returns all fills.

8. `scripts/journal_mcp_server.py` — add three MCP tools:
   - `get_fills(date)` — returns fills for a date from SQLite
   - `get_trades(date)` — returns trades for a date from SQLite
   - `get_summary()` — computes all dashboard metrics from SQLite trades+fills tables.
     Identical metrics to `write_dashboard()` in trade_export.py:
     Total Trades (all-time), Net P/L (all-time), Win Rate (all-time), Latest Day P/L/Gross/
     Commissions/Fees/Count, Avg Daily Gain, Avg Daily Loss (excl top 5 worst days),
     Monthly P/L per month, Yearly P/L per year, All-Time P/L, Biggest Loss Days (Top 5),
     Biggest Gain Days (Top 5), Monthly P/L excl top 5 loss days, Monthly P/L top 5 capped
     at -$250, First 5 Min vs Rest of Day breakdown, Options summary.
     Extract the computation logic from write_dashboard() into _compute_summary() helper;
     get_summary calls _compute_summary and returns the result dict.

9. `scripts/compute_edge_table.py` — switch from openpyxl to SQLite query via fill_reader
10. `scripts/session_forensic.py` — switch fills/trades reads to SQLite
11. `scripts/backfill_analysis.py` — switch to SQLite if it currently reads xlsx

### Phase 4: Cleanup

12. Stop writing dashboard sheet (remove write_dashboard() call from run_daily_update.py / journal_derive_trades.py)
13. Keep journal.xlsx as read-only archive — do NOT delete it
14. Update project_status.md System Architecture section

## Files to Create

- `context/phases/a11_journal_sqlite/NOTES.md` — this file
- `scripts/migrate_journal_to_sqlite.py` — one-time migration script
- `alembic/versions/<hash>_add_fills_and_trades_tables.py` — Alembic migration

## Files to Modify

- `core_os/db/models.py` — add FillRecord + TradeRecord ORM models
- `adapters/broker/tos/import_to_excel.py` — add write_fills_to_db()
- `adapters/broker/tos/trade_export.py` — add export_trades_to_db() + _compute_summary()
- `adapters/broker/tos/fill_reader.py` — add read_fills_from_db()
- `scripts/journal_mcp_server.py` — add get_fills, get_trades, get_summary tools
- `scripts/compute_edge_table.py` — SQLite reader
- `scripts/session_forensic.py` — SQLite reader
- `scripts/backfill_analysis.py` — SQLite reader (verify first)
- `scripts/run_daily_update.py` — remove write_dashboard() call; add export_trades_to_db() call

## Test Files

- `tests/core_os/db/test_models_a11.py` — FillRecord + TradeRecord ORM, constraint tests
- `tests/scripts/test_migrate_journal.py` — migration idempotency
- `tests/adapters/broker/tos/test_trade_export_sqlite.py` — manual field preservation
- `tests/scripts/test_journal_mcp_server.py` — add tests for get_fills, get_trades, get_summary

## Out of Scope

- Deleting journal.xlsx (kept as archive)
- Options FIFO derivation
- Dashboard sheet deletion (left in xlsx, just stop writing to it)
- Alembic auto-migration (run manually: `alembic upgrade head`)

## Acceptance Criteria

- [ ] `fills` table in bars.db with fill_id UNIQUE constraint
- [ ] `trades` table in bars.db with trade_id UNIQUE constraint
- [ ] `migrate_journal_to_sqlite.py` reads journal.xlsx → inserts into SQLite; idempotent on re-run
- [ ] `import_to_excel.py` writes fills to SQLite `fills` table (dual-write)
- [ ] `trade_export.py` writes trades to SQLite `trades` table; manual fields preserved across re-derivation
- [ ] `fill_reader.py` reads fills from SQLite by date
- [ ] `compute_edge_table.py` reads from SQLite
- [ ] `session_forensic.py` reads from SQLite
- [ ] `journal_mcp_server.py` exposes `get_fills`, `get_trades`, `get_summary` MCP tools
- [ ] `get_summary` returns all metrics from dashboard tab (same computation, same numbers)
- [ ] Re-running derivation for a date with manual fields: execution_quality and mistake_tag survive
- [ ] `pytest -q` passes with no regressions
- [ ] Career docs updated (5 files)
- [ ] System Architecture section in project_status.md updated

## Post-Merge Steps (on Mac Mini)

After the PR merges and `git pull`:
```
python scripts/migrate_journal_to_sqlite.py
```
This is a one-time migration. It reads journal.xlsx and populates the fills + trades tables.
The pipeline then writes to both SQLite and xlsx (dual-write) so no data is lost if a
rollback is needed.
