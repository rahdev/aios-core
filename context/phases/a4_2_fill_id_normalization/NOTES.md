# A4.2 — fill_id Normalization

## Problem

`compute_fill_id` in `adapters/broker/tos/import_to_excel.py` hashes the
raw TOS CSV row verbatim. Two sources of instability:

1. **Timezone**: `Exec Time` is exported in the user's local timezone.
   Moving PT→ET shifts every timestamp string 3 hours → every fill_id
   changes → 0 duplicates skipped → full journal duplication on re-import.

2. **Net Price precision**: TOS changed decimal places between exports
   (e.g. "445.76667" → "445.7667") → additional fill_id mismatches.

## Fix

### `adapters/broker/tos/import_to_excel.py`

**`compute_fill_id`** — add `source_tz` param; normalize before hashing:
- `Exec Time`: parse with `source_tz` → convert to UTC → ISO string
  `"%Y-%m-%dT%H:%M:%SZ"` in hash. Same moment = same hash regardless of
  which timezone TOS used at export time.
- `Net Price`, `Price`: round to 4 decimal places (`f"{float(val):.4f}"`)
  before hashing. Stable across TOS precision changes.
- Fall back to raw string if parsing fails (never crash).

New signature:
  `def compute_fill_id(row, occurrence=0, source_tz="America/New_York")`

**`import_fills`**:
- Change default: `source_tz: str = "America/New_York"`
- Pass `source_tz` to `compute_fill_id(row, occurrence=occ, source_tz=source_tz)`

### `scripts/run_daily_update.py`
- Add `--source-tz` argparse arg (default `"America/New_York"`)
- Pass `source_tz=args.source_tz` to `import_fills()`

### `scripts/update_journal_from_export.py`
- Add `--source-tz` argparse arg (default `"America/New_York"`)
- Thread through to `run_daily_update` namespace

### `scripts/migrate_fill_ids.py` (new file)
One-time migration — recomputes all existing fill_ids using
source_tz="America/Los_Angeles" (existing fills were imported as PT).

Algorithm:
1. Load `data/output/journal.xlsx` fills_clean with openpyxl
2. Read header row to identify column positions for fill_id and all raw_* columns
3. Read all raw values into a list of dicts keyed by EXPECTED_COLUMNS names
4. Sort by content columns (same stable sort as import_fills) to get correct
   occurrence counts
5. Recompute fill_id for each row using source_tz="America/Los_Angeles"
6. Write new fill_ids back to fill_id column
7. Save workbook
8. Print: "Migrated N fill_ids"

## Tests (`tests/adapters/broker/tos/test_import_to_excel.py`)

Add to `TestFillId` class:

1. **Same moment, different timezone → same fill_id:**
   - Row A: Exec Time "1/12/26 06:32:31", compute with source_tz="America/Los_Angeles"
   - Row B: Exec Time "1/12/26 09:32:31", compute with source_tz="America/New_York"
   - Assert fill_id(A) == fill_id(B)

2. **Net Price precision stable:**
   - Row A: Net Price "445.76667", Row B: Net Price "445.7667"
   - All other fields identical
   - Assert fill_id(A) == fill_id(B)

3. **Malformed Exec Time falls back gracefully:**
   - Row with Exec Time "invalid-timestamp"
   - Assert compute_fill_id() returns a valid 64-char hex string (no exception)

## Acceptance Criteria
- [ ] `pytest -q` passes
- [ ] `python scripts/migrate_fill_ids.py` prints "Migrated 5290 fill_ids" (or current count)
- [ ] `/daily_update` with current tos_ytd.csv prints skipped >= existing fill count (0 new adds if no new fills)
- [ ] Career docs updated
- [ ] Phase marked COMPLETE in context/project_status.md
