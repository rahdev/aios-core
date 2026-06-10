# A7 — Analytics & Performance Intelligence

## Goal

Compute a historical edge table from all tagged trades (Mar 5 2026 onwards) that
answers: which tag combinations actually produced positive expectancy? This validates
the criteria before WF17 (real-time alerting) fires alerts based on those criteria.
The edge table is saved as `artifacts/edge_table/edge_table.json` and is the primary
WF17 consumption artifact.

---

## Scope

**New files:**
- `scripts/compute_edge_table.py` — computation script (kill switch, audit, schema gate)
- `core_os/schemas/edge_table.schema.json` — JSON schema for output validation
- `.claude/commands/edge_analysis.md` — slash command wrapper
- `tests/scripts/test_compute_edge_table.py` — unit tests

**Out of scope:** No changes to `domain/`, `adapters/`, journal pipeline scripts, or
existing slash commands. Do not modify `session_forensic.py` or `backfill_analysis.py`.

---

## A-Track Requirements (ALL required)

- **Kill switch:** Check `is_kill_switch_active()` from `core_os.safety.kill_switch`
  at the top of `main()` and `run_compute_edge_table()`. Exit non-zero if active.
- **Audit events:** Use `AuditLogger(domain="trading")` from `core_os.audit.audit_log`.
  Emit: `edge_table_start`, `edge_table_computed`, `schema_validation_pass` or
  `schema_validation_fail`, `edge_table_saved`, `edge_table_complete`.
- **Input snapshot:** Call `audit_logger.save_input(input_data, input_hash)` before
  any computation. Use `hash_dict` from `core_os.utils.hashing` for the hash.
- **Schema gate:** Call `validate(output_data, "edge_table")` from
  `core_os.schemas.validate` before writing any output. If validation fails, emit
  `schema_validation_fail` audit event and exit non-zero. Do not write partial output.

---

## Script: `scripts/compute_edge_table.py`

### Constants

```python
CUTOFF_DATE = "2026-03-05"   # Only trades from this date forward have bar-dependent tags
MIN_SAMPLE_N = 20            # Below this n: edge_signal = INSUFFICIENT_DATA
TAG_COLUMNS = [
    "auction_state", "setup_tag", "location_tag", "market_state",
    "acceptance_type", "decision_quality", "entry_type", "vwap_condition",
]
DEPTH3_TRIPLES = [           # Only these WF17-relevant triples at depth 3
    ("auction_state", "setup_tag", "location_tag"),
    ("setup_tag", "location_tag", "market_state"),
    ("setup_tag", "location_tag", "acceptance_type"),
    ("auction_state", "location_tag", "market_state"),
]
REPO = Path(__file__).resolve().parent.parent
DEFAULT_JOURNAL = REPO / "data/output/journal.xlsx"
DEFAULT_OUTPUT_DIR = REPO / "artifacts/edge_table"
```

### Data Loading

`_load_tagged_trades(journal_path: Path) -> pd.DataFrame`

- Read `trades_derived` sheet from journal.xlsx
- Parse `open_timestamp` to datetime
- **Filter: `df = df[df["open_timestamp"] >= pd.Timestamp(CUTOFF_DATE)]`** — this must
  happen before any computation. Pre-Mar-5 trades have empty tag fields and will skew
  every edge metric.
- For each column in TAG_COLUMNS: fill NaN with `""` (empty string)
- Return filtered DataFrame. On any exception, return empty DataFrame and log warning.

### Edge Entry Computation

`_compute_edge_entry(group_df: pd.DataFrame, tags_dict: dict, depth: int) -> dict`

Computes one edge record for a group of trades sharing the same tag values.

Returns dict with these keys (all required — schema will reject missing fields):
- `key`: `"|".join(f"{k}={v}" for k, v in sorted(tags_dict.items()))` — pipe-joined, alphabetically sorted
- `tags`: tags_dict
- `depth`: int (1, 2, or 3)
- `n`: len(group_df)
- `expectancy`: round(group_df["net_pnl"].mean(), 2) — average P&L per trade
- `win_rate`: round(len(group_df[group_df["net_pnl"] > 0]) / n * 100, 1)
- `std`: round(group_df["net_pnl"].std(), 2) if n > 1 else 0.0
- `ci95_half_width`: round(1.96 * std / (n ** 0.5), 2) if n > 1 else 0.0
- `total_pnl`: round(group_df["net_pnl"].sum(), 2)
- `edge_signal`: (see logic below)
- `note`: empty string unless edge_signal is INSUFFICIENT_DATA

**edge_signal logic (evaluate in order):**
1. `n < MIN_SAMPLE_N` → `"INSUFFICIENT_DATA"`
2. `ci95_half_width > abs(expectancy)` → `"UNCERTAIN"` (CI crosses zero)
3. `expectancy > 0` → `"POSITIVE_EDGE"`
4. `expectancy < 0` → `"NEGATIVE_EDGE"`
5. else → `"NEUTRAL"` (expectancy == 0.0, rare)

### Computation Functions

`_compute_marginals(df: pd.DataFrame) -> list[dict]`

For each column in TAG_COLUMNS:
- Group df by that column
- For each group value: skip if value is `""` (empty string); call `_compute_edge_entry`
- Return list of all entries across all columns

`_compute_pairs(df: pd.DataFrame) -> list[dict]`

For each pair in `itertools.combinations(TAG_COLUMNS, 2)`:
- Group df by both columns
- For each group: skip if any value is `""`; call `_compute_edge_entry`
- Return list of all entries

`_compute_depth3_triples(df: pd.DataFrame) -> list[dict]`

For each triple in `DEPTH3_TRIPLES`:
- Group df by all three columns
- For each group: skip if any value is `""`; call `_compute_edge_entry`
- Return list of all entries

`_compute_time_of_day(df: pd.DataFrame) -> list[dict]`

- Localize `open_timestamp` to US/Pacific (or treat as naive PST — trades are already
  in Pacific time based on 06:30 session start)
- Floor to 30-minute buckets
- For each bucket in 06:30–13:00: compute n, expectancy, win_rate, total_pnl
- Return list of dicts: `{"bucket": "HH:MM", "n": N, "expectancy": X, "win_rate": X, "total_pnl": X}`
- Only include buckets with n > 0

`_compute_compliance_trend(df: pd.DataFrame) -> list[dict]`

- Group by `open_timestamp.dt.date`
- For each date: total trades, violations (where `trade_allowed` == "N"), compliance_rate, net_pnl
- Return list sorted ascending by date
- `compliance_rate = round((total - violations) / total * 100, 1) if total > 0 else 100.0`

`_compute_drawdown_trend(df: pd.DataFrame) -> list[dict]`

- Group by `open_timestamp.dt.date`
- For each date: sort trades by `open_timestamp`, compute cumulative net_pnl, find
  peak-to-trough drawdown (max drawdown = max(cumulative) - min(cumulative[argmax:]))
- Return list: `{"date": "YYYY-MM-DD", "max_drawdown": X, "net_pnl": X}` sorted ascending

### Edge Table Assembly

`_build_edge_table(all_entries: list[dict]) -> dict`

- Build `entries` dict: `{entry["key"]: entry for entry in all_entries}`
- Compute summary:
  - `n_entries_total`: len(entries)
  - `n_positive_edge`: count of entries where edge_signal == "POSITIVE_EDGE"
  - `n_negative_edge`: count where edge_signal == "NEGATIVE_EDGE"
  - `n_uncertain`: count where edge_signal == "UNCERTAIN"
  - `n_insufficient`: count where edge_signal == "INSUFFICIENT_DATA"

### Public Lookup Function (WF17 interface)

`lookup_edge(edge_table: dict, query_tags: dict) -> dict | None`

WF17 calls this at alert time to retrieve edge data for a live setup.

```python
from itertools import combinations

def lookup_edge(edge_table: dict, query_tags: dict) -> dict | None:
    entries = edge_table.get("entries", {})
    sorted_items = sorted(query_tags.items())
    for depth in range(len(sorted_items), 0, -1):
        for combo in combinations(sorted_items, depth):
            key = "|".join(f"{k}={v}" for k, v in combo)
            if key in entries:
                return entries[key]
    return None
```

This function must be importable without side effects:
`from scripts.compute_edge_table import lookup_edge`

### Main Orchestration

`run_compute_edge_table(journal_path: Path, output_dir: Path) -> str`

Returns human-readable report text. Steps:
1. Kill switch check — return error string if active
2. `audit_logger = AuditLogger(domain="trading")`
3. Build input_data dict: journal_path, CUTOFF_DATE, MIN_SAMPLE_N, TAG_COLUMNS, generated_at (UTC isoformat)
4. `input_hash = hash_dict(input_data)` from `core_os.utils.hashing`
5. `audit_logger.save_input(input_data, input_hash)`
6. `audit_logger.log("edge_table_start", {"input_hash": input_hash[:12]})`
7. `tagged_df = _load_tagged_trades(journal_path)` — if empty, return "No tagged trades found." with audit event
8. Compute all sections: marginals, pairs, triples, time_of_day, compliance_trend, drawdown_trend
9. `audit_logger.log("edge_table_computed", {"n_entries": len(all_entries)})`
10. Assemble full output dict matching schema
11. `is_valid, error = validate(output_dict, "edge_table")`
    - If not valid: log `schema_validation_fail`, return error string, exit
    - If valid: log `schema_validation_pass`
12. `output_dir.mkdir(parents=True, exist_ok=True)`
13. Write `output_dir / "edge_table.json"` (overwrite each run)
14. Write `output_dir / f"{date.today().isoformat()}.md"` (human report)
15. `audit_logger.log("edge_table_saved", {"paths": [...]})`
16. `audit_logger.log("edge_table_complete")`
17. Return report text

`main()`

```python
parser = argparse.ArgumentParser()
parser.add_argument("--journal", type=Path, default=DEFAULT_JOURNAL)
parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
parser.add_argument("--json", action="store_true", help="Output JSON payload to stdout")
args = parser.parse_args()

if is_kill_switch_active():
    print("KILL SWITCH ACTIVE — aborting.")
    sys.exit(1)

if args.json:
    # Run computation and print JSON to stdout for slash command consumption
    ...
else:
    result = run_compute_edge_table(args.journal, args.output_dir)
    print(result)
```

---

## Schema: `core_os/schemas/edge_table.schema.json`

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "EdgeTable",
  "type": "object",
  "required": [
    "generated_at", "data_cutoff", "n_tagged_trades", "min_sample_threshold",
    "tag_columns", "entries", "time_of_day", "compliance_trend",
    "drawdown_trend", "summary"
  ],
  "additionalProperties": false,
  "properties": {
    "generated_at": { "type": "string" },
    "data_cutoff": { "type": "string" },
    "n_tagged_trades": { "type": "integer", "minimum": 0 },
    "min_sample_threshold": { "type": "integer", "minimum": 1 },
    "tag_columns": { "type": "array", "items": { "type": "string" } },
    "entries": {
      "type": "object",
      "additionalProperties": {
        "type": "object",
        "required": ["key","tags","depth","n","expectancy","win_rate","std",
                     "ci95_half_width","total_pnl","edge_signal","note"],
        "properties": {
          "key":            { "type": "string" },
          "tags":           { "type": "object" },
          "depth":          { "type": "integer", "minimum": 1, "maximum": 3 },
          "n":              { "type": "integer", "minimum": 0 },
          "expectancy":     { "type": "number" },
          "win_rate":       { "type": "number" },
          "std":            { "type": "number" },
          "ci95_half_width":{ "type": "number" },
          "total_pnl":      { "type": "number" },
          "edge_signal": {
            "type": "string",
            "enum": ["POSITIVE_EDGE","NEGATIVE_EDGE","UNCERTAIN","NEUTRAL","INSUFFICIENT_DATA"]
          },
          "note": { "type": "string" }
        }
      }
    },
    "time_of_day": {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["bucket","n","expectancy","win_rate","total_pnl"],
        "properties": {
          "bucket":     { "type": "string" },
          "n":          { "type": "integer" },
          "expectancy": { "type": "number" },
          "win_rate":   { "type": "number" },
          "total_pnl":  { "type": "number" }
        }
      }
    },
    "compliance_trend": {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["date","total","violations","compliance_rate","net_pnl"],
        "properties": {
          "date":            { "type": "string" },
          "total":           { "type": "integer" },
          "violations":      { "type": "integer" },
          "compliance_rate": { "type": "number" },
          "net_pnl":         { "type": "number" }
        }
      }
    },
    "drawdown_trend": {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["date","max_drawdown","net_pnl"],
        "properties": {
          "date":         { "type": "string" },
          "max_drawdown": { "type": "number" },
          "net_pnl":      { "type": "number" }
        }
      }
    },
    "summary": {
      "type": "object",
      "required": ["n_entries_total","n_positive_edge","n_negative_edge","n_uncertain","n_insufficient"],
      "properties": {
        "n_entries_total":  { "type": "integer" },
        "n_positive_edge":  { "type": "integer" },
        "n_negative_edge":  { "type": "integer" },
        "n_uncertain":      { "type": "integer" },
        "n_insufficient":   { "type": "integer" }
      }
    }
  }
}
```

---

## Slash Command: `.claude/commands/edge_analysis.md`

Follow the exact pattern of `.claude/commands/session_forensic.md`.

Steps:
1. Run `python scripts/compute_edge_table.py --json` via Bash. Capture stdout.
2. Parse JSON. If `"error"` key present, print error and stop.
3. Print formatted report with sections:
   - **Overview:** n_tagged_trades, data_cutoff, generated_at, summary counts
   - **Top Edge Signals:** POSITIVE_EDGE entries sorted by expectancy desc (show key, n, expectancy, win_rate, ci95_half_width)
   - **Risk Signals:** NEGATIVE_EDGE entries sorted by expectancy asc
   - **Time-of-Day P&L:** table with bucket, n, expectancy, win_rate, total_pnl
   - **Compliance Trend (last 14 days):** date, compliance_rate%, violations/total, net_pnl
   - **Drawdown Trend (last 14 days):** date, max_drawdown, net_pnl
   - **Depth-3 Highlights:** DEPTH3_TRIPLES entries with n >= MIN_SAMPLE_N, sorted by expectancy desc
4. Print artifact confirmation: `edge_table.json` and dated `.md` paths.

---

## Tests: `tests/scripts/test_compute_edge_table.py`

Follow `tests/scripts/test_session_forensic.py` conventions exactly.

### Fixture builder

```python
def _make_tagged_trades(rows: list[dict]) -> pd.DataFrame:
    """Build a trades_derived-like DataFrame with tag columns."""
    defaults = {
        "open_timestamp": pd.Timestamp("2026-03-10 09:00:00"),
        "net_pnl": 0.0,
        "trade_allowed": "Y",
        "auction_state": "opening",
        "setup_tag": "momentum",
        "location_tag": "range_low",
        "market_state": "trend",
        "acceptance_type": "rejection",
        "decision_quality": "high_quality",
        "entry_type": "limit",
        "vwap_condition": "pullback_to_vwap",
    }
    return pd.DataFrame([{**defaults, **r} for r in rows])
```

### Test classes

**`TestLoadTaggedTrades`**
- `test_cutoff_filters_pre_mar5_trades`: rows with 2026-02-28 and 2026-03-10 timestamps; only Mar 10 row returned
- `test_empty_trades_derived_returns_empty_df`: sheet with no data rows
- `test_nan_tag_columns_filled_with_empty_string`: NaN in location_tag → ""

**`TestComputeEdgeEntry`**
- `test_insufficient_data_when_n_below_threshold`: 5 rows → edge_signal INSUFFICIENT_DATA
- `test_positive_edge_when_all_winners_and_low_variance`: 30 rows all net_pnl=+$10 → POSITIVE_EDGE
- `test_negative_edge_when_all_losers_and_low_variance`: 30 rows all net_pnl=-$10 → NEGATIVE_EDGE
- `test_uncertain_when_high_variance`: 25 rows alternating +$50/-$50 → UNCERTAIN
- `test_key_is_alphabetically_sorted`: tags_dict with z-key before a-key → key starts with a-key

**`TestComputeMarginals`**
- `test_all_tag_columns_produce_entries`: DataFrame with all 8 TAG_COLUMNS populated → entries for all 8
- `test_empty_string_tag_values_skipped`: rows where location_tag="" → no entry for location_tag=""

**`TestComputeTimeOfDay`**
- `test_30min_bucket_assignment`: trade at 07:15 → bucket "07:00"; trade at 07:30 → bucket "07:30"
- `test_only_trading_hours_included`: trade at 14:00 → not in output

**`TestComputeComplianceTrend`**
- `test_compliance_rate_calculation`: 10 trades on one date, 2 with trade_allowed="N" → compliance_rate=80.0
- `test_sorted_ascending_by_date`: rows from 3 dates in random order → output sorted by date asc

**`TestBuildEdgeTable`**
- `test_keys_unique`: no duplicate keys in entries dict
- `test_summary_counts_match_entries`: n_positive_edge == count of POSITIVE_EDGE in entries

**`TestRunComputeEdgeTable`** (integration, uses tmp_path)
- `test_kill_switch_blocks_run`: create STOP_TRADING file → non-zero return, no artifacts written
- `test_artifacts_saved_on_success`: real xlsx with 25 tagged trades → edge_table.json and dated .md exist
- `test_input_snapshot_saved`: input_{hash}.json exists in audit log dir after run
- `test_schema_validation_of_output`: output JSON loads and passes validate("edge_table")

**`TestLookupEdge`**
- `test_exact_depth3_match`: query with 3 tags, exact key exists → returns that entry
- `test_falls_back_to_depth2`: query with 3 tags, only depth-2 key exists → returns depth-2 entry
- `test_falls_back_to_depth1`: query with 3 tags, only depth-1 key exists → returns depth-1 entry
- `test_returns_none_when_no_match`: query tags not in entries → returns None

---

## Verification Commands

```bash
# Unit tests
source .venv/bin/activate
pytest tests/scripts/test_compute_edge_table.py -v

# Full suite must still pass
pytest -q

# Run script end-to-end
python scripts/compute_edge_table.py
# Expected output: summary line + artifact paths

# Validate output structure
python3 -c "
import json
et = json.load(open('artifacts/edge_table/edge_table.json'))
assert et['n_tagged_trades'] >= 1685, f'Expected >=1685, got {et[\"n_tagged_trades\"]}'
assert 'entries' in et
print('Entries:', len(et['entries']))
print('POSITIVE_EDGE:', et['summary']['n_positive_edge'])
print('NEGATIVE_EDGE:', et['summary']['n_negative_edge'])
print('UNCERTAIN:', et['summary']['n_uncertain'])
print('INSUFFICIENT_DATA:', et['summary']['n_insufficient'])
"

# WF17 lookup interface
python3 -c "
from scripts.compute_edge_table import lookup_edge
import json
et = json.load(open('artifacts/edge_table/edge_table.json'))
r = lookup_edge(et, {'setup_tag': 'momentum', 'location_tag': 'breakout'})
if r:
    print(f'Depth: {r[\"depth\"]}  n: {r[\"n\"]}  signal: {r[\"edge_signal\"]}  E: {r[\"expectancy\"]}')
else:
    print('No match found')
"

# Kill switch blocks
touch config/STOP_TRADING
python scripts/compute_edge_table.py
echo "Exit code: $?"
rm config/STOP_TRADING
# Expected: exit code 1, no artifacts written
```

---

## Definition of Done

- [ ] `pytest tests/scripts/test_compute_edge_table.py` passes (all test classes)
- [ ] `pytest -q` full suite passes
- [ ] `artifacts/edge_table/edge_table.json` generated with valid schema
- [ ] `artifacts/edge_table/YYYY-MM-DD.md` generated
- [ ] Kill switch check verified
- [ ] Audit events emitted (edge_table_start through edge_table_complete)
- [ ] Input snapshot saved to audit log dir
- [ ] `lookup_edge()` importable and returns correct fallback behavior
- [ ] `/edge_analysis` command works end-to-end
- [ ] Career docs updated (all 5 files)
- [ ] Phase A7 marked COMPLETE in `context/project_status.md`
