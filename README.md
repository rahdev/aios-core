# Core Agent OS

Domain-agnostic agent orchestration framework.

## Structure

- `core_os/` - Core framework (domain-agnostic)
  - `runner/` - Agent execution engine
  - `schemas/` - Data validation schemas
  - `safety/` - Safety checks and constraints
  - `audit/` - Logging and audit trail
  - `utils/` - Shared utilities
- `adapters/` - Domain-specific adapters
  - `trading/` - Trading domain adapter
- `scripts/` - Executable scripts
- `config/` - Configuration files
- `artifacts/` - Generated outputs
- `tests/` - Test suite

## Installation

```bash
pip install -e ".[dev]"
```

## Running Tests

```bash
pytest
```

## Usage

```bash
python -m core_os.runner
```
