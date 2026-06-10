# Architect Context — Core Agent OS

Single-page system map. Read this after `CLAUDE.md` and `core_principles.md` to navigate the codebase without exploratory code reads.

---

## 1. System Purpose

Build a **deterministic, advisory-only trading journal** that:
- Ingests raw broker fills (TOS CSV) idempotently
- Derives closed trades via FIFO matching
- Populates an Excel workbook (fills_clean + trades_derived sheets)
- Feeds a dashboard with true P/L (future phases)

**Advisory only.** The system never places orders or commits capital. All outputs are decision-support artifacts. No prescriptive language in code, comments, or output.

---

## 2. Layer Boundaries

```
core_os/                   ← runtime framework
  runner/                     orchestration, job lifecycle
  schemas/                    JSON schema validation
  audit/                      append-only audit events
  safety/                     kill switch, fail-closed gates
  utils/                      shared utilities
  RULE: never import adapters/ or domain/ here

domain/trading/journal/    ← broker-agnostic domain models
  models.py                   Fill, Trade dataclasses
  fifo_engine.py              deterministic FIFO trade derivation
  RULE: no broker-specific logic here; no openpyxl imports

adapters/broker/tos/       ← TOS-specific I/O
  csv_parser.py               schema validation, raw string ingestion
  fill_mapper.py              raw TOS row → canonical Fill
  fill_reader.py              reads canonical fills from fills_clean (List[Fill])
  import_to_excel.py          fill_id dedup, fills_clean append
  trade_export.py             Trade[] → trades_derived (clear-and-rewrite)
  RULE: may import domain/; must not import core_os/ runner

scripts/                   ← CLI entrypoints only
  journal_import.py           import fills from TOS CSV
  journal_derive_trades.py    derive trades and export
  RULE: thin wrappers; no business logic in scripts

data/                      ← data files
  templates/journal_template.xlsx   committed (schema reference)
  input/                    CSV exports (not committed)
  output/                   generated workbooks (not committed)
```

**Import direction:** `scripts/` → `adapters/` → `domain/` → (stdlib only)

---

## 3. Data Flow

```
TOS CSV export
    │
    ▼ adapters/broker/tos/csv_parser.py
    │  • strict schema validation (EXPECTED_COLUMNS)
    │  • all columns read as raw strings
    │  • returns pd.DataFrame
    │
    ▼ adapters/broker/tos/import_to_excel.py
    │  • compute fill_id = SHA-256(all EXPECTED_COLUMNS values)
    │    NaN Unnamed:0 → str(row.name) fallback
    │  • skip rows whose fill_id already exists in fills_clean
    │  • append new rows to fills_clean (columns A–K canonical + L fill_id + M+ raw)
    │  • when account= provided: populate A–K via fill_mapper
    │  • dashboard formulas verified unchanged before save
    │
    ▼ adapters/broker/tos/fill_reader.py
    │  • reads canonical fills from fills_clean sheet
    │  • returns List[Fill]
    │
    ▼ domain/trading/journal/fifo_engine.py
    │  • derive_trades(fills) → List[Trade]
    │  • flat-to-flat position lifecycle; FIFO lot queue
    │  • reversals are atomic: close current + open new
    │  • pro-rated fees on split fills
    │
    ▼ adapters/broker/tos/trade_export.py
       • export_trades(trades, wb) → writes trades_derived sheet
       • clear-and-rewrite (deletes all rows > 1, rewrites fresh)
       • fail-closed header validation before any write
       • sort: newest close_timestamp first
```

---

## 4. Fill Model Invariants

| Invariant | Detail |
|---|---|
| `fill_id` determinism | SHA-256 of `\|`-joined EXPECTED_COLUMNS values; NaN `Unnamed: 0` → `str(row.name)` |
| Idempotent import | Existing fill_ids are skipped; never double-imported |
| Canonical A–K | Populated only when `account=` passed; never overwritten once non-null |
| Row-atomic writes | `_write_canonical_fill` writes all A–K or none (checks emptiness first) |
| Raw data preserved | Original CSV values stored verbatim in raw_* columns (M+) |
| Dashboard safety | Formula snapshot taken before/after import; mismatch → RuntimeError |

---

## 5. Trade Model Invariants

| Invariant | Detail |
|---|---|
| Flat-to-flat | Trade emitted only when position returns to 0 |
| FIFO lots | Entry lots consumed in FIFO order on exit |
| Reversal atomic | Long 100 → Sell 150 = close 100 (emit trade) + open Short 50 |
| Pro-rated fees | commission/fees split proportionally when a fill spans two trades |
| `total_quantity` | Sum of all matched lot quantities (may exceed peak position) |
| `max_abs_position` | `max(abs(signed_running_position))` across all fills in lifecycle |
| `trade_id` | SHA-256 of `sorted(entry_fill_ids + exit_fill_ids)` |
| Deterministic replay | Same fills → same trades; no randomness, no wall-clock dependency |

**`total_quantity` vs `max_abs_position` example:**
SELL 100 → SELL 100 → BUY 100 → SELL 100 → BUY 100 → BUY 100:
`total_quantity = 300`, `max_abs_position = 200`

---

## 6. Excel Workbook Schema

**Sheet: `fills_clean`**
| Cols | Content |
|---|---|
| A–K (1–11) | Canonical: timestamp, symbol, side, quantity, price, commission, fees, broker, account, order_id, external_trade_id |
| L (12) | `fill_id` (SHA-256 hash) |
| M+ (13+) | Raw TOS columns: `raw_unnamed_0`, `raw_exec_time`, `raw_spread`, … |

**Sheet: `trades_derived`**
| Col | Field | Precision |
|---|---|---|
| 1 | trade_id | string |
| 2 | symbol | string |
| 3 | side | LONG / SHORT |
| 4 | open_timestamp | naive datetime |
| 5 | close_timestamp | naive datetime |
| 6 | total_quantity | 4 dp |
| 7 | avg_entry_price | 4 dp |
| 8 | avg_exit_price | 4 dp |
| 9 | gross_pnl | 2 dp |
| 10 | total_commission | 2 dp |
| 11 | total_fees | 2 dp |
| 12 | net_pnl | 2 dp |
| 13 | holding_minutes | integer |
| 14 | max_abs_position | 4 dp |

---

## 7. What Agents CAN Do

- Implement phase scope tasks described in an approved plan
- Add or modify tests to enforce new behavior
- Modify files explicitly listed in the approved plan
- Scaffold new phase working directories (`scripts/scaffold_phase.py`)
- Read any file to understand context before proposing changes

## 8. What Agents CANNOT Do Without Explicit Approval

- Change FIFO matching logic, sort keys, lot queue, or PnL calculations
- Add external Python dependencies
- Commit directly to `develop` or `main` (PRs only)
- Place orders or take live market action
- Expand scope beyond the current phase boundary
- Overwrite manual/canonical fields that are already populated
