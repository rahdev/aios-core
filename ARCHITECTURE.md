# ARCHITECTURE.md — aios-core

## Purpose

`aios-core` is a reusable AI Operating System foundation.
It provides the infrastructure that every domain (trading, VA claims, CRE, etc.) needs
without containing any domain-specific logic.

---

## Layer map

```
aios-core/src/aios/
│
├── workflows/          ← How work runs
│   ├── runner.py           Generic AI workflow executor (kill switch + validation + audit)
│   ├── pipeline.py         Multi-step sequential pipeline
│   └── result.py           WorkflowResult / StepResult contracts
│
├── agents/             ← How AI is called
│   ├── interfaces.py       AIAgent / StructuredAgent protocols
│   └── base.py             BaseAgent with retry + audit hooks
│
├── validation/         ← What inputs/outputs must satisfy
│   ├── engine.py           JSON Schema validator (jsonschema or stdlib fallback)
│   └── exceptions.py       ValidationError, MappingError
│
├── logging/            ← What happened and when
│   ├── audit.py            Append-only AuditLogger (domain-agnostic)
│   └── events.py           Standard event name constants
│
├── safety/             ← What must be stopped
│   ├── kill_switch.py      File-sentinel emergency stop
│   └── allowlist.py        Generic fail-closed allowlist
│
├── state/              ← Where things are persisted
│   ├── sqlite_store.py     SQLAlchemy engine + Base (no domain models)
│   └── checkpoints.py      Step checkpoint store for restartable workflows
│
├── artifacts/          ← What workflows produce
│   └── builder.py          Typed artifact writer (JSON, text, markdown)
│
├── prompts/            ← What prompts are available
│   └── registry.py         File-backed prompt loader + variable substitution
│
├── documents/          ← What documents are ingested
│   ├── ingest.py           Multi-format document reader (txt, md, json, csv, pdf)
│   └── chunking.py         Token/paragraph/line chunking utilities
│
├── config/             ← How config is loaded
│   └── loader.py           .env loader, require_env, optional_env
│
├── cli/                ← How entrypoints are structured
│   └── base.py             Argument parsing, log(), exit codes
│
├── utils/              ← Generic helpers
│   ├── hashing.py          SHA-256 deterministic hashing
│   ├── dates.py            UTC timestamps, duration, ISO parse
│   ├── io.py               JSON/JSONL file I/O, directory helpers
│   └── text.py             slugify, truncate, text normalization
│
├── types/              ← Shared contracts
│   └── contracts.py        ArtifactWriter, Validator, AuditSink protocols
│                           DECISION_ALLOW / DECISION_BLOCK constants
│
└── schemas/            ← Only truly generic schemas
    └── gate_decision.schema.json   ALLOW/BLOCK decision contract
```

---

## What aios-core must NEVER contain

| Category | Examples |
|---|---|
| Trading logic | FIFO engine, VWAP, setup_detector, fills, bar data |
| VA claim logic | Rating tables, CFR references, claim types |
| CRE logic | Cap rates, NOI, underwriting models |
| Broker integrations | Schwab, TOS, any broker API |
| Domain ORM models | Bar, Trade, Fill, Level — these live in domain repos |
| Domain schemas | schwab_transactions.json, trade_plan.json — domain repos |
| Heavy ML/data deps | pandas, openpyxl, numpy as hard dependencies |

---

## How to build a new domain

```python
# 1. Install aios-core
pip install -e ../aios-core

# 2. Extend Base with domain models
from aios.state.sqlite_store import Base
from sqlalchemy import Column, Integer, String

class MyDomainRecord(Base):
    __tablename__ = "my_records"
    id = Column(Integer, primary_key=True)
    name = Column(String)

# 3. Use WorkflowRunner for any AI-gated step
from aios.workflows.runner import WorkflowRunner

runner = WorkflowRunner(
    domain="my_domain",
    kill_switch_path=Path("config/STOP_MY_DOMAIN"),
)
result = runner.run(input_data, my_ai_fn)

# 4. Audit everything
from aios.logging.audit import AuditLogger
logger = AuditLogger("my_domain")
logger.log("step_complete", {"rows": 42})

# 5. Use the kill switch
from aios.safety.kill_switch import is_kill_switch_active
if is_kill_switch_active(Path("config/STOP_MY_DOMAIN")):
    sys.exit(1)
```

---

## Dependency rules

```
aios-core  → stdlib, sqlalchemy (optional: jsonschema)
domains    → aios-core + their own deps
scripts    → domain packages
```

Core never imports domains. Domains never import each other.

---

## Import path convention

```python
from aios.workflows.runner import WorkflowRunner
from aios.logging.audit import AuditLogger
from aios.safety.kill_switch import is_kill_switch_active
from aios.utils.hashing import hash_dict
from aios.state.sqlite_store import Base, make_engine
```
