# A8 — SQLite Bar Migration

## Context

Bar data is stored as flat JSON files:
`artifacts/market_data/YYYY-MM-DD/TSLA_1min.json`

Each file has structure: `{"symbol": "TSLA", "empty": false, "candles": [{"open": 393.95, "high": 394.79, "low": 386.81, "close": 387.51, "volume": 12769, "datetime": 1773014400000}, ...]}`

Currently 32 JSON files exist. Cross-date queries require loading many files.
A8 migrates this to SQLite using SQLAlchemy ORM for fast queryable bar access.
JSON files are kept as backup — migration is additive, not destructive.

**A-track phase.** Must satisfy: schema gate, audit events, kill switch check,
deterministic input snapshot.

**Database:** SQLAlchemy ORM + Alembic migrations. Start SQLite, migrate to
PostgreSQL later by changing connection string only. Never use raw sqlite3.

---

## What to Build

### 1. `core_os/db/` — Database infrastructure

**`core_os/db/__init__.py`** — empty

**`core_os/db/engine.py`** — SQLAlchemy engine + session factory

```python
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, DeclarativeBase
import os
from pathlib import Path

DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{Path('data/bars.db').resolve()}")

engine = create_engine(DATABASE_URL, echo=False)
SessionLocal = sessionmaker(bind=engine)

class Base(DeclarativeBase):
    pass
```

**`core_os/db/models.py`** — Bar ORM model

```python
from sqlalchemy import Column, String, Integer, Float, DateTime, UniqueConstraint
from core_os.db.engine import Base

class Bar(Base):
    __tablename__ = "bars"

    id        = Column(Integer, primary_key=True, autoincrement=True)
    symbol    = Column(String, nullable=False)
    date      = Column(String, nullable=False)   # YYYY-MM-DD
    timestamp = Column(DateTime, nullable=False) # naive PST
    open      = Column(Float, nullable=False)
    high      = Column(Float, nullable=False)
    low       = Column(Float, nullable=False)
    close     = Column(Float, nullable=False)
    volume    = Column(Integer, nullable=False)

    __table_args__ = (
        UniqueConstraint("symbol", "timestamp", name="uq_bar_symbol_timestamp"),
    )
```

### 2. `alembic/` — Alembic migration setup

Run `alembic init alembic` and configure `alembic.ini` + `alembic/env.py` to:
- Use `DATABASE_URL` from env
- Import `Base` from `core_os.db.engine`
- Auto-generate migrations from models

Create initial migration:
```bash
alembic revision --autogenerate -m "create bars table"
alembic upgrade head
```

Commit the generated migration file.

### 3. `scripts/migrate_bars_to_sqlite.py` — One-time migration script

Reads all existing JSON files and inserts into SQLite. Idempotent — uses
`INSERT OR IGNORE` (via UniqueConstraint) so safe to re-run.

```
Usage: python scripts/migrate_bars_to_sqlite.py [--dry-run]
```

- Kill switch check at entry
- Audit event: `bars_migration_start`, `bars_migration_complete`
- Input snapshot: save list of JSON files processed to `artifacts/trading/YYYY-MM-DD/migration_input_{hash}.json`
- Progress: print per-date count (e.g. `2026-03-09  TSLA: 390 bars inserted`)
- Summary: total files, total bars inserted, total skipped (duplicates)
- `--dry-run`: prints what would be inserted without writing

### 4. `scripts/backfill_bars.py` — Update to write to SQLite

After fetching bars from Schwab API, write to BOTH SQLite AND JSON file (keep JSON as backup).

Add after the existing `out_path.write_text(json.dumps(data, indent=2))` line:
```python
_insert_bars_to_db(symbol, trade_date, data["candles"])
```

Add `_insert_bars_to_db(symbol, date, candles)` helper:
- Opens SQLAlchemy session
- Bulk inserts candles with `INSERT OR IGNORE` (skip duplicates)
- Closes session

### 5. `domain/trading/journal/tag_engine.py` — Update `_load_bars()` to read from SQLite

Current: reads from JSON file at `market_data_dir / date / "{symbol}_1min.json"`

New: try SQLite first, fall back to JSON if not found in DB.

```python
def _load_bars(trade_date, symbol, market_data_dir):
    # Try SQLite first
    bars = _load_bars_from_db(trade_date, symbol)
    if bars:
        return bars
    # Fall back to JSON
    path = market_data_dir / trade_date.isoformat() / f"{symbol}_1min.json"
    ...existing JSON loading logic...
```

Add `_load_bars_from_db(trade_date, symbol) -> list | None`:
- Query `Bar` where `symbol=symbol AND date=date.isoformat()`
- Order by `timestamp`
- Return list of dicts in same format as JSON candles: `{"open": ..., "high": ..., "low": ..., "close": ..., "volume": ..., "datetime": epoch_ms}`
- Return `None` if no rows found

### 6. `core_os/schemas/bars_migration.schema.json` — Output schema

Schema for the migration summary artifact:
```json
{
  "type": "object",
  "required": ["generated_at", "files_processed", "bars_inserted", "bars_skipped", "dates"],
  "properties": {
    "generated_at": {"type": "string"},
    "files_processed": {"type": "integer"},
    "bars_inserted": {"type": "integer"},
    "bars_skipped": {"type": "integer"},
    "dates": {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["date", "symbol", "inserted", "skipped"],
        "properties": {
          "date": {"type": "string"},
          "symbol": {"type": "string"},
          "inserted": {"type": "integer"},
          "skipped": {"type": "integer"}
        }
      }
    }
  }
}
```

### 7. `tests/scripts/test_migrate_bars_to_sqlite.py` — Unit tests

```python
class TestMigrateBarsToSqlite:
    def test_inserts_bars_from_json(tmp_path, monkeypatch): ...
    def test_idempotent_on_rerun(tmp_path): ...  # second run skips duplicates
    def test_dry_run_does_not_write(tmp_path): ...
    def test_kill_switch_blocks(monkeypatch): ...

class TestLoadBarsFromDb:
    def test_returns_bars_in_correct_format(): ...  # datetime field is epoch_ms
    def test_returns_none_when_no_rows(): ...
    def test_falls_back_to_json_when_db_empty(tmp_path): ...
```

### 8. `.gitignore` — Add `data/bars.db`

Add `data/bars.db` to `.gitignore` (database file, never committed).

---

## Files to Create / Modify

- `core_os/db/__init__.py` — **new**
- `core_os/db/engine.py` — **new** SQLAlchemy engine + Base
- `core_os/db/models.py` — **new** Bar ORM model
- `alembic/` — **new** Alembic migration setup + initial migration
- `alembic.ini` — **new**
- `scripts/migrate_bars_to_sqlite.py` — **new** one-time migration
- `scripts/backfill_bars.py` — write to SQLite after API fetch
- `domain/trading/journal/tag_engine.py` — `_load_bars()` reads SQLite first
- `core_os/schemas/bars_migration.schema.json` — **new**
- `tests/scripts/test_migrate_bars_to_sqlite.py` — **new**
- `.gitignore` — add `data/bars.db`
- `pyproject.toml` — add `sqlalchemy` and `alembic` to dependencies
- `context/project_status.md` — A8 phase section + COMPLETE + backlog updates
- All 5 career docs

---

## A-track Requirements

- **Kill switch** — `migrate_bars_to_sqlite.py` checks `config/STOP_TRADING` at entry
- **Audit events** — `bars_migration_start`, `bars_migration_complete`, `schema_validation_pass/fail`
- **Input snapshot** — list of JSON files processed saved to `artifacts/trading/YYYY-MM-DD/`
- **Schema gate** — migration summary validated against `bars_migration.schema.json`
- **Determinism** — same JSON files → same DB rows (UniqueConstraint prevents duplicates)

---

## Acceptance Criteria

- [ ] `core_os/db/models.py` defines `Bar` with UniqueConstraint on (symbol, timestamp)
- [ ] `alembic upgrade head` creates `bars` table cleanly
- [ ] `migrate_bars_to_sqlite.py` migrates all 32 existing JSON files; exits 0
- [ ] Re-running migration is idempotent (no duplicate rows)
- [ ] `backfill_bars.py` writes to SQLite AND keeps JSON backup
- [ ] `tag_engine._load_bars()` reads from SQLite first, falls back to JSON
- [ ] Kill switch blocks migration
- [ ] Audit events fire for migration start/complete
- [ ] `pytest -q` passes (all existing tests + new migration tests)
- [ ] `data/bars.db` is in `.gitignore`
- [ ] `sqlalchemy` and `alembic` added to `pyproject.toml` dependencies
- [ ] Career docs updated (all 5 files)
- [ ] Phase marked COMPLETE in `context/project_status.md`

---

## Verification

```bash
# Run migration
python scripts/migrate_bars_to_sqlite.py
# Expected: 32 files processed, ~12,000+ bars inserted

# Confirm DB has data
python3 -c "
from sqlalchemy import create_engine, text
engine = create_engine('sqlite:///data/bars.db')
with engine.connect() as conn:
    count = conn.execute(text('SELECT COUNT(*) FROM bars')).scalar()
    dates = conn.execute(text('SELECT COUNT(DISTINCT date) FROM bars')).scalar()
    print(f'Bars: {count}, Dates: {dates}')
"

# Confirm tag_engine still works
python scripts/journal_derive_trades.py
# Expected: same output as before — SQLite read, tags computed

# Full test suite
pytest -q
```

---

## Autonomous Execution Sequence

1. `git checkout develop && git pull && git checkout -b feature/phase-a8-sqlite-bar-migration`
2. Write NOTES.md spec (this file) on branch, push
3. On Mac Mini: `git fetch && git checkout feature/phase-a8-sqlite-bar-migration && python scripts/run_phase.py A8 sqlite-bar-migration --spec-file context/phases/a8_sqlite_bar_migration/NOTES.md`
4. Mac Mini agent: implements, tests, career docs, COMPLETE, pushes, `gh pr create`
5. MacBook: `git pull`, review PR on GitHub, merge
6. `/promote` on MacBook
7. **Human:** merge promotion PR on GitHub
8. `/promote_done` on MacBook
9. Mac Mini: `git checkout develop && git pull && python scripts/migrate_bars_to_sqlite.py`
