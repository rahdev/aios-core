# MIGRATION.md — Phase 1 Analysis

Generated: 2026-06-09  
Source: `<original-repo-root>/aios-core` (production reference, read-only)

---

## 1. What is genuinely reusable (→ aios-core)

These modules contain zero domain-specific logic and map 1:1 to the new library structure.

| Source (production) | Target (aios-core) | Notes |
|---|---|---|
| `core_os/runner/job_runner.py` | `aios/workflows/runner.py` | Fully generic AI workflow executor |
| `core_os/audit/audit_log.py` | `aios/logging/audit.py` | Remove `domain="trading"` default |
| `core_os/safety/kill_switch.py` | `aios/safety/kill_switch.py` | 1:1 copy, already clean |
| `core_os/safety/allowlist.py` | `aios/safety/allowlist.py` | Rename symbol refs to generic |
| `core_os/schemas/validate.py` | `aios/validation/engine.py` | Clean, no domain assumptions |
| `core_os/utils/hashing.py` | `aios/utils/hashing.py` | Pure stdlib, 1:1 copy |
| `core_os/utils/time.py` | `aios/utils/dates.py` | Pure stdlib, 1:1 copy |
| `core_os/db/engine.py` | `aios/state/sqlite_store.py` | Remove `bars.db` hardcode; expose factory |
| `core_os/schemas/gate_decision.schema.json` | `aios/schemas/gate_decision.schema.json` | Generic ALLOW/BLOCK contract |

---

## 2. Trading-domain contamination inside core_os (PRIMARY VIOLATION)

`core_os/db/models.py` is the single most critical violation.
It lives inside `core_os/` but contains **8 ORM models that are 100% trading-specific**:

| Model | Reason it is domain-specific |
|---|---|
| `Bar` | 1-min OHLCV bars — trading market data |
| `Alert` | setup_detector alerts — trading signal logic |
| `IntradayFill` | intraday broker fills — trading journal |
| `FillRecord` | canonical journal fills — trading journal |
| `TradeRecord` | derived trades, FIFO P&L, tags — trading journal |
| `Level` | price zones, significance scoring — trading levels engine |
| `MarketStateSignal` | VWAP/ATR/premarket signals — trading context |
| `TradePlan` | AI-generated trade plans, Claude response — trading AI |

**These must all move to `aios-domain-trading/`.**

Other contaminated schemas in `core_os/schemas/`:
- `bars_migration.schema.json` → trading domain
- `edge_table.schema.json` → trading domain
- `market_snapshot.schema.json` → trading domain (has `symbol`, `price`)

`gate_decision.schema.json` is the only truly generic schema (ALLOW/BLOCK + confidence).

---

## 3. Domain layer (→ aios-domain-trading, all of it)

| Module | Classification |
|---|---|
| `domain/trading/journal/models.py` | Fill + Trade dataclasses — trading |
| `domain/trading/journal/fifo_engine.py` | FIFO matching engine — trading |
| `domain/trading/journal/tag_engine.py` | Setup/rule tagging — trading |
| `adapters/broker/tos/` | TOS CSV + Excel pipeline — trading broker |
| `adapters/broker/schwab/` | Schwab OAuth + API client — trading broker |
| `adapters/trading/daily_job.py` | Daily pipeline orchestrator — trading |
| `schemas/schwab_transactions.json` | Schwab API response schema — trading |
| `schemas/trade_plan.json` | Claude trade plan schema — trading |
| `scripts/` (all 40+ scripts) | Trading-specific entrypoints |

---

## 4. Import dependency map

Scripts pull from `core_os` in two ways:

**Safe (reusable infra) — these imports work in aios-core:**
```
from core_os.audit.audit_log import AuditLogger
from core_os.safety.kill_switch import is_kill_switch_active
from core_os.schemas.validate import validate
from core_os.utils.hashing import hash_dict
from core_os.utils.time import utc_now_iso
```

**Domain-contaminated — these must move to aios-domain-trading:**
```
from core_os.db.models import Alert
from core_os.db.models import Bar
from core_os.db.models import FillRecord, TradeRecord
from core_os.db.models import IntradayFill
from core_os.db.models import Level, MarketStateSignal
from core_os.db.models import TradePlan
from core_os.db.engine import SessionLocal
from core_os.db.engine import engine
```

**Boundary violation (domain imports core db models):**
```
domain/trading/journal/tag_engine.py:
    from core_os.db.models import Bar   ← domain reaching into core

adapters/broker/tos/fill_reader.py:
    from core_os.db.models import FillRecord  ← adapter reaching into core

adapters/broker/tos/import_to_excel.py:
    from core_os.db.models import FillRecord  ← adapter reaching into core
```

---

## 5. Extraction risk assessment

| Area | Risk | Reason |
|---|---|---|
| `core_os/db/models.py` | HIGH | Every script imports from it; breaking it breaks all launchctl jobs |
| Alembic migrations | HIGH | Tightly coupled to combined models file |
| `adapters/broker/tos/` | MEDIUM | Imports both domain models and core_os db models |
| `scripts/*.py` | MEDIUM | 40+ scripts; most import from `core_os.db.models` |
| `core_os/runner/job_runner.py` | LOW | Clean interfaces; only imports from within core_os |
| `core_os/audit/`, `safety/`, `utils/` | LOW | Minimal coupling, easy extraction |

---

## 6. Recommended extraction sequence

### Step 1 — Extract pure utilities (zero risk)
Copy `hashing.py`, `time.py`, `validate.py`, `kill_switch.py`, `audit_log.py`
into new aios-core. No production changes.

### Step 2 — Extract workflow runner (low risk)
Copy `job_runner.py` → `aios/workflows/runner.py`. Update imports to use step 1 modules.

### Step 3 — Extract DB engine as generic factory (low risk)
Build `aios/state/sqlite_store.py` with clean factory pattern.
Remove `bars.db` hardcode. Provide `make_engine(url)` + `Base` for domains to extend.

### Step 4 — Build aios-domain-trading (medium, isolated)
Move ALL 8 ORM models into domain. Create domain `models.py`.
Update domain Alembic env to import from domain models only.
Scripts in domain can import `from aios.state import Base, make_engine`.

### Step 5 — Verify production untouched
Run existing `pytest` in the original repo. All 751+ tests must still pass.
launchctl jobs must still point to original repo scripts.

---

## 7. launchctl dependency map

All active launchd plists reference scripts in the original repo path:
- `<original-repo-root>/aios-core/scripts/setup_detector.py`
- `<original-repo-root>/aios-core/scripts/run_daily_pipeline.py`
- etc.

**Production launchctl is safe**: it uses absolute paths to the original repo.
The new `next-gen-dev/` workspace is entirely separate.
No launchd job points to `next-gen-dev/` — they are isolated by path.

---

## 8. What aios-core must NOT contain (enforced)

- Any ORM model with trading column names (symbol, bar, fill, trade, pnl)
- Any reference to VWAP, ATR, FIFO, setup_detector, levels
- Any broker-specific logic (Schwab, TOS, order types)
- Any `.claude/commands/` trading workflows
- Any `journal_` anything
- pandas or openpyxl as hard dependencies
- The `mcp` library (domain concern)
