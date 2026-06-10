# aios-core

Reusable AI Operating System foundation.

Provides the infrastructure any AI workflow domain needs:
governed execution, fail-closed safety, schema validation,
append-only audit, deterministic replay, SQLite state, and
document ingestion — without any domain-specific logic.

## Install (development)

```bash
pip install -e .
# With schema validation support:
pip install -e ".[validation]"
```

## What's included

| Package | Purpose |
|---|---|
| `aios.workflows` | Workflow runner, pipeline, result contracts |
| `aios.agents` | Agent interfaces, base class with retry + audit |
| `aios.validation` | JSON Schema validation engine |
| `aios.logging` | Append-only audit logger, event constants |
| `aios.safety` | Kill switch (file sentinel), allowlist |
| `aios.state` | SQLAlchemy Base + engine factory, checkpoints |
| `aios.artifacts` | Typed artifact builder (JSON, text, markdown) |
| `aios.prompts` | File-backed prompt registry |
| `aios.documents` | Multi-format document ingest + chunking |
| `aios.config` | .env loader, require_env |
| `aios.cli` | Argument parsing helpers, log() |
| `aios.utils` | Hashing, dates, I/O, text |
| `aios.types` | Protocols, constants |

## Run tests

```bash
pip install -e ".[dev]"
pytest -v
```

## What this is NOT

- Not a trading system
- Not a broker integration
- Not a VA claim processor
- Not a CRE underwriter

Those are domain repos that depend on this library.
See `ARCHITECTURE.md` for the full layer map.
See `MIGRATION.md` for the extraction analysis from the production system.

## Key principles

1. **Fail-closed**: invalid input → BLOCK, never silent best-effort
2. **Deterministic replay**: input saved before processing; same input → same output
3. **Advisory-only**: system gates decisions; never takes action autonomously
4. **Kill switch wins**: file sentinel overrides everything
5. **Audit as system-of-record**: append-only events, no mutation
