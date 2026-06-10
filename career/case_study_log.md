# Case Study Log — Core Agent OS

Structured documentation of architectural decisions and outcomes by phase.

---

## Phase A1 — Raw Journal Ingestion

**Status:** Complete

### Problem

Trading fill data exported from ThinkOrSwim (TOS) as CSV needed to be ingested into a governed Excel journal. The process had to support repeated imports without duplication, preserve dashboard formulas, and maintain a clean separation between raw broker data and canonical domain fields.

### Architectural Risk

- **Silent duplication.** Importing the same CSV twice could produce duplicate fill records, inflating trade counts and P/L calculations downstream.
- **Schema drift.** If the broker changed CSV column names or ordering, the parser could silently misinterpret fields — mapping prices to quantities or dropping columns without error.
- **Formula corruption.** Automated writes to the Excel workbook could overwrite or shift dashboard formulas, producing incorrect metrics with no visible indication of breakage.
- **Type coercion.** Pandas default behavior infers types from column content, which could silently convert string identifiers to integers or truncate leading zeros.

### Design Decision

- **SHA-256 content-based deduplication.** Each row is hashed using all raw column values with a deterministic pipe-delimited concatenation. The resulting `fill_id` is stored alongside the row. On subsequent imports, existing hashes are loaded and duplicate rows are skipped.
- **Fail-closed schema validation.** The parser compares actual CSV columns against an expected column list. Any mismatch — extra columns, missing columns, renamed columns — raises `SchemaMismatchError` immediately. No best-effort parsing.
- **All columns loaded as strings.** `dtype=str` is passed to `pd.read_csv()`, preventing all implicit type inference. Type conversion is deferred to the explicit mapping phase (A2).
- **Formula snapshot verification.** Before any write, all dashboard formulas are captured. After the write, formulas are re-read and compared. If any formula changed, the save is aborted.
- **Deep copy on load.** The parser returns `df.copy(deep=True)` to prevent accidental mutation of the source DataFrame.

### Outcome

- Idempotent CSV-to-Excel pipeline operational.
- 8 test cases covering schema validation, idempotency, deep-copy semantics, and error paths.
- CI pipeline (GitHub Actions) running pytest on all protected branches.
- Canonical `Fill` dataclass established as the broker-agnostic domain model.
- Dashboard formulas verified safe across all automated imports.

### Lessons Learned

- **Load everything as strings first.** Deferring type coercion to an explicit phase eliminates an entire class of silent data corruption bugs. The small cost in explicitness pays for itself immediately.
- **Hash-based deduplication is cheap insurance.** SHA-256 computation is negligible relative to Excel I/O. Making deduplication the default removes the need for careful import sequencing.
- **Formula preservation requires active verification, not passive hope.** Snapshot-and-compare is the only reliable way to ensure automated writes don't corrupt spreadsheet formulas.

---

## Phase A2 — Canonical Fill Mapping

**Status:** Complete

### Problem

Raw broker data (strings in TOS CSV format) needed to be mapped into canonical domain fields with correct types: timezone-aware timestamps, decimal-precision financial values, and validated enumerated fields. This mapping had to be deterministic, explicit, and safe to re-run.

### Architectural Risk

- **Timezone errors.** TOS timestamps are in Pacific time. Naive conversion to UTC would produce incorrect results during DST transitions (spring forward / fall back), creating off-by-one-hour errors in time-series analysis.
- **Floating-point corruption.** Converting price strings to Python `float` introduces IEEE 754 rounding errors. These compound across aggregation and reconciliation, producing unexplained penny discrepancies.
- **Partial writes.** If canonical mapping fails mid-row (e.g., valid timestamp but invalid price), the system could leave some canonical columns populated and others empty, creating inconsistent records.
- **Silent coercion.** Without explicit validation, empty strings, whitespace, or unexpected formats could be silently converted to zeros or defaults, producing records that look correct but contain fabricated data.

### Design Decision

- **ZoneInfo-based timezone conversion.** Timestamps are parsed as naive datetimes, localized to the source timezone (America/Los_Angeles) using `ZoneInfo`, then converted to UTC. `ZoneInfo` handles DST transitions correctly by design. Display output converts back to local time as naive datetime for spreadsheet compatibility.
- **Decimal type throughout.** All financial values (price, quantity, commission, fees) are parsed from strings to `Decimal` — never `float`. Precision is preserved through the entire pipeline.
- **Row-atomic writes.** Canonical columns A–K are written only when ALL cells in the row are empty. If any canonical cell is already populated, the row is skipped entirely. No partial overwrites are possible.
- **Fail-closed parsing with field context.** Every parsing function (`parse_tos_timestamp`, `parse_decimal`, `parse_quantity`) raises `MappingError` on any invalid input. Error messages include the field name, the raw value, and the expected format. Empty strings, NaN, and whitespace are all explicitly rejected.
- **Account-gated activation.** Canonical mapping only runs when an `account` parameter is provided. Without it, the system operates in A1 mode (raw data only), ensuring backward compatibility.

### Outcome

- Canonical columns A–K populated correctly for all 2,470+ production fills.
- 29+ test cases covering timestamp parsing (including DST edge cases), decimal precision, quantity sign handling, full row mapping, error conditions, and determinism verification.
- Row-atomic writes verified — no partial canonical records in any test scenario.
- Idempotent: re-running the pipeline produces identical canonical output.
- Dashboard formulas preserved through all A2 operations.

### Lessons Learned

- **Timezone correctness is not optional in financial systems.** A one-hour error in a fill timestamp can misattribute trades to the wrong session, corrupting daily P/L calculations. `ZoneInfo` makes correctness the default rather than something that has to be manually implemented.
- **Decimal vs float is a non-negotiable choice for money.** The performance cost of `Decimal` is irrelevant at this data volume. The correctness cost of `float` is unacceptable in any financial context.
- **Row-atomic writes eliminate an entire class of recovery problems.** If the system can never create a partial record, there is no need for partial-record detection, cleanup, or recovery logic. The invariant eliminates the problem rather than managing it.
- **Fail-closed with field context makes debugging trivial.** When `MappingError("price: cannot parse '' as decimal")` is raised, the root cause is immediately obvious. Investing in error message quality pays for itself on the first debugging session.

---

---

## Phase WF2 — PR Preparation Automation

**Status:** Complete

### Problem

Opening a PR was fully manual: no validation of diff scope, no automated acceptance criteria checking, no enforcement of PR title conventions, and no structured artifact output for downstream tooling. Each PR required human recall of governance rules that could instead be enforced by a script.

### Design Decision

- **Deterministic validation script** (`scripts/pr_prepare.py`): validates diff scope, runs pytest, checks PR template headings, generates a convention-based PR title, and writes structured artifacts (`pr_title.txt`, `validation_report.md`, `proposed_status_patch.diff`) to `artifacts/pr_prepare/`.
- **Rule-based AC checkbox patching**: a keyword-match rule table maps acceptance criteria lines in `project_status.md` to validator flags. Only objectively verifiable ACs are auto-checked; subjective ACs require manual sign-off.
- **`--apply-status` flag**: writes checkbox-only edits back to disk; never auto-marks a phase heading `(COMPLETE)` — that requires human verification.
- **Fail-closed throughout**: non-zero exit on any validation failure; no best-effort fallback.
- **`/pr` slash command** (`.claude/commands/pr.md`): reads the validation report and full diff, generates a PR body grounded in actual code changes. Updated A10 to include a post-`gh pr create` reminder to request Copilot review on GitHub before merging.

### Outcome

- `scripts/pr_prepare.py`: 289 lines, 7 validation steps, 3 artifact outputs.
- `tests/scripts/test_pr_prepare.py`: 144 lines covering diff collection, phase parsing, WF restriction guard, AC rule matching, status patch generation, and CLI integration.
- `/pr` command wired to `settings.json` for discovery.
- All pytest passing; WF restricted-path guard verified.

### Skills Demonstrated

- **Python CLI design**: argparse with multi-flag interface; staged validation pipeline with numbered steps.
- **Git automation via subprocess**: `git diff --name-only`, `git fetch`, three-dot diff range (`base...HEAD`).
- **Regex parsing**: extracting phase headings, titles (en-dash / hyphen variants), and AC checkbox lines from Markdown.
- **Unified diff generation**: `difflib.unified_diff` for human-readable proposed status patches.
- **Rule-based automation**: keyword-match table mapping AC text to validator flags; idempotent checkbox patching.
- **Fail-closed system design**: every validation step exits non-zero on failure with a clear error message; no silent fallback.
- **Claude Code slash command authoring**: structured prompt in `.claude/commands/pr.md` that chains script output into LLM-assisted PR generation.
- **Test design for CLI scripts**: unit tests for pure functions + subprocess-based integration test for the full script entrypoint.

---

## Phase WF4 — Daily Ops Automation

**Status:** Complete

### Problem

Daily journal updates required multiple manual steps: export raw CSV from TOS,
run an extract script, run a separate import script with the correct `--account`
flag, then manually delete the sensitive raw file. Omitting `--account` caused
canonical columns A–K to remain empty, which made `fill_reader` silently skip
all fills — the journal appeared stale with no error message.

A second failure mode emerged during live use: fill_id hashes were computed using
the DataFrame positional index as a fallback when `Unnamed: 0` was NaN (always
the case in Account Trade History exports). TOS exports newest-first, so any
new fills added to the top of the file shifted every existing row's index,
rotating all stored fill_ids and causing all 3,600+ historical fills to be
re-imported as duplicates on the next run.

### Architectural Risk

- **Silent data loss.** Missing `--account` flag left canonical columns empty;
  fill_reader read only canonical columns, so all fills were invisible to the
  derive step. No error; journal silently stale.
- **Hash instability.** Positional-index fallback in `compute_fill_id` made
  fill_ids rotate on every TOS re-export, breaking idempotent deduplication.
- **Sensitive data retention.** Raw TOS export (full account activity) lingered
  on disk indefinitely after a successful import with no automated cleanup.
- **Multi-step manual process.** Each daily update required remembering the
  correct sequence and flags — a recurring source of operator error.

### Design Decision

- **Single entry point.** `update_journal_from_export.py` chains all steps:
  extract Account Trade History section → backup workbook → import fills →
  derive trades → delete raw export. One command, zero manual steps.
- **Safe defaults.** `--account` defaults to `TOS_PRIMARY` in both
  `run_daily_update.py` and `update_journal_from_export.py`, eliminating the
  silent failure mode entirely.
- **Sort-stable fill_id hash.** `import_fills` now sorts the DataFrame by all
  12 content columns (ascending) before computing hashes. New fills (later
  timestamps) land at the end of the sorted order; all existing fills keep
  their positions across re-exports. `Unnamed: 0` is excluded from the hash;
  `row.name` in the sort-stable order serves as a tiebreaker for fills with
  identical content (partial fills at the same second and price).
- **Fail-open raw delete.** Raw export deletion logs a warning and exits 0 on
  `OSError` — a delete failure is not worth aborting an otherwise successful
  import.

### Outcome

- Single-command daily workflow operational:
  `python scripts/update_journal_from_export.py --raw data/input/raw_export.csv`
- Fill_id hash stable across TOS re-exports: re-running same CSV → 0 added,
  N skipped (idempotency verified in production).
- 11 new test cases across 3 test files; full suite at 199 tests passing.
- Journal through 3/4/26: 3,740 fills, 1,571 trades.

### Lessons Learned

- **Silent failure modes are worse than loud ones.** The `--account` footgun
  produced a journal that looked healthy but contained no canonical data. A
  fail-closed default (`account="TOS_PRIMARY"`) costs nothing and eliminates
  the entire failure class.
- **Hash stability requires reasoning about the full data lifecycle.** A hash
  function that is correct for a single export can be silently broken by a
  re-export with different ordering. Testing idempotency end-to-end (not just
  unit-testing the hash function) is the only reliable way to catch this.
- **Sort before hash, not after.** Establishing a deterministic sort order
  before computing identifiers makes the identifiers independent of upstream
  ordering decisions (broker, export tool, file format). The sort is cheap;
  the debugging cost of hash instability is not.

---

## Phase A4 — Dashboard Activation

**Status:** Complete

### Problem

Derived trade data was computed and written to `trades_derived` each pipeline run, but the `dashboard` sheet contained only static labels with no values. There was no way to get a quick summary of P/L, win rate, or monthly performance without manually querying the `trades_derived` sheet. The original scope assumed Excel formulas would populate the dashboard — but Excel formulas pointing at generated sheet data are fragile, break silently when sheet structure changes, and would need manual maintenance.

### Architectural Risk

- **Excel formula fragility.** Formulas referencing `trades_derived` columns by position would silently return wrong results if the column layout ever changed. No automated validation would catch this.
- **Stale dashboard state.** Without a clear-and-rewrite mechanism, the dashboard could show metrics from a prior run while `trades_derived` contained fresh data.
- **Scope creep / precision loss.** Delegating arithmetic to Excel formulas introduces floating-point representation issues and removes the ability to apply `Decimal` rounding rules consistently.
- **Layer boundary violation risk.** Dashboard logic placed in the script entrypoint would break the adapter/script separation in the clean architecture.

### Design Decision

- **Python-written values, not Excel formulas.** `write_dashboard(trades, wb)` is added to `adapters/broker/tos/trade_export.py`, keeping it alongside `export_trades()` in the same adapter module that owns all Excel writes.
- **Clear-and-rewrite idempotency.** Same pattern as `export_trades()` — all rows after the title row are deleted before fresh metrics are written. Running twice produces identical output.
- **Metrics computed in-memory from the trades list.** The trades list is already in memory at the point `write_dashboard()` is called. No additional I/O or re-reading required.
- **Fail-closed on missing sheet.** `ValueError` raised immediately if the dashboard sheet is absent — consistent with the existing `export_trades()` contract.
- **Average R Multiple deferred.** This metric requires stop-loss data from `trades_review` (always a manual entry). A placeholder string is written rather than silently omitting the field.
- **Latest Day P/L.** The most recent trading day's P/L is surfaced as a first-class summary metric with the date embedded in the label (`Latest Day P/L (YYYY-MM-DD)`). Gives immediate daily context at the top of the dashboard without navigating the monthly breakdown.
- **Monthly and yearly P/L expand dynamically.** One row per calendar month/year present in the data, sorted chronologically. Layout adapts to the data range without configuration.
- **Biggest Loss Days (Top 5).** The 5 worst single-day losses surfaced with dates and P/L. Identifies the specific sessions where risk management broke down.
- **Biggest Gain Days (Top 5).** The 5 best single-day gains surfaced with dates and P/L. Shows what peak performance looks like.
- **Monthly P/L excl. top 5 loss days.** Monthly P/L recomputed after removing trades from the 5 worst global loss days. Key diagnostic for whether consistent edge is undermined by a small number of blow-up sessions.
- **First 5 Min vs Rest of Day.** Trades opened 06:30–06:34 Pacific (first 5 min after NYSE open) vs all other trades — count, total P/L, win rate, avg P/L/trade. Enables direct evidence-based decision on whether to trade the market open.
- **Avg Daily Gain / Avg Daily Loss (excl. top 5 worst days).** Separates typical session performance from outlier blow-up days. The avg daily loss metric deliberately excludes the top 5 worst days to surface what a "normal bad day" looks like — distinct from the catastrophic sessions that skew the all-time total.
- **Monthly P/L with top 5 loss days capped at -$250.** Shows monthly P/L if a hard daily stop-loss of $250 had been enforced on each of the 5 worst days — translates the data directly into a concrete risk management question: what would have been preserved with a daily loss limit?

### Outcome

- Dashboard auto-populates on every `journal_derive_trades.py` run.
- Verified live against 1,719 real trades: all 3 months flip positive without top 5 loss days. First 5 min (-$0.80/trade avg) vs rest of day (-$1.14/trade avg). Avg daily gain +$133.10 vs avg daily loss (excl. outliers) -$76.45 — the 5 outlier sessions (148–231 trades each vs median 15) account for the full all-time loss.
- 16 new test cases covering fail-closed, summary metrics, latest day P/L, avg daily gain/loss, biggest loss/gain days, monthly excl. loss days, monthly capped loss days, first-5-min split, idempotency, title row preservation, and no-mutation-of-other-sheets guarantees.
- 215 total tests passing; no regressions.
- **Five governance gaps discovered and fixed across two commands.** A4 was the first real end-to-end test of the full governance automation. The run surfaced missing steps in both `/phase_close` and `/promote`, all fixed and committed in-phase:
  - `/phase_close`: (1) clean-tree gate — stops if any uncommitted files exist; (2) explicit commit of `project_status.md` after `/pr` applies AC checkboxes; (3) automated branch push before printing `gh pr create`.
  - `/promote`: (4) pull integration + run `pytest -q` before creating promotion PR; (5) delete local and remote feature branch after PR creation (remote delete fail-open if already deleted on GitHub). Human reminder added to pull develop and run pytest after merge.

### Skills Demonstrated

- Clean architecture adapter pattern (Excel writes owned in `adapters/`, not `scripts/`)
- Idempotent clear-and-rewrite pattern applied consistently across all sheet writes
- Test-driven design: behavior specified in tests before implementation finalized
- Decimal precision (`_q2()`) applied to all P/L aggregations
- Fail-closed invariant extended to dashboard sheet validation
- Python dictionary-based monthly/yearly grouping with deterministic sort ordering
- Governance tooling self-improvement: five gaps identified during real end-to-end test, all fixed in the same phase
- Custom Claude Code slash commands (`/phase_close` and `/promote` both hardened with enforcement steps)

---

## Phase A3.2 — Fill-ID Stability Fix

**Status:** Complete

### Problem

`compute_fill_id` used `row.name` (the row's positional index in the sorted DataFrame) as a tiebreaker to distinguish fills with identical content. This produced a guaranteed daily failure: TOS YTD re-exports include historical fills sorted newest-first, and any new historical fills inserted mid-sort shifted every subsequent row's `.name` value. On the first Monday re-export, Jan 20 fills inserted at sorted_idx=183 caused 4,065 of 4,113 existing fills to receive new fill_ids — the deduplication hash treated them as new records, re-imported everything, and doubled all P/L figures across the entire journal with no error or warning.

The bug was silent: `(N added, 0 skipped)` looked like a normal import. The only indication was dashboard values suddenly reporting 2x the expected P/L.

### Architectural Risk

- **Silent data multiplication.** Every Monday (or any re-export that includes new historical fills) would double all P/L figures. No error; no warning. The result looked correct but was completely wrong.
- **Tiebreaker semantics mismatch.** `row.name` was intended to distinguish truly duplicate fills (same second, same symbol, same qty, same price). But positional index is not a property of the fill — it is an artifact of the sort order. Any insertion at an earlier sort position invalidates all subsequent identifiers.
- **Recovery scope.** Since the corruption affected all fill_ids in the journal, the fix required clearing and reimporting from the full YTD CSV — not a partial patch.

### Design Decision

- **Replace positional tiebreaker with occurrence counter.** `compute_fill_id` now accepts an `occurrence: int = 0` parameter. For each row, occurrence is the count of how many rows with byte-for-byte identical content appeared earlier in the sorted DataFrame. This is stable across re-exports: occurrence only changes if a new fill with exactly matching content (same second, same side, same qty, same symbol, same price, same order type) sorts before an existing fill — an extremely rare edge case vs. the guaranteed daily breakage of the position approach.
- **Occurrence computed in `import_fills` before dedup.** A `Counter` over content keys tracks how many times each content signature has been seen. Each row calls `compute_fill_id(row, occurrence=count)` then increments the counter. The key excludes `Unnamed: 0` (always NaN in Account Trade History exports), matching the hash exclusion.
- **Migration: clear and reimport.** Since all existing fill_ids in the journal were computed with the old algorithm, they could not be patched in place. The full YTD CSV was re-imported from scratch: journal reset to empty template, reimported 4,248 fills (added=4248, skipped=0), re-derived 1,793 trades.
- **Three tests updated.** `test_same_content_different_position_differ` → `test_same_content_different_occurrence_differ` (tests `occurrence=0 != occurrence=1`); `test_unnamed_0_excluded_same_occurrence_same_hash` (removed `name=5` args); `test_unnamed_0_value_does_not_affect_hash` (removed `name=0` args).

### Outcome

- Fill_ids now stable across YTD re-exports. Re-importing the same CSV twice: 0 added, 4,248 skipped.
- Dashboard shows correct non-doubled values: Jan -$1,504.52, Feb -$171.74, Mar -$716.54 (matches last known-good backup exactly).
- 215 tests passing; no regressions.
- Recovery completed from full YTD CSV: 4,248 fills → 1,793 trades → correct dashboard in single pipeline run.

### Lessons Learned

- **A tiebreaker must be a property of the data, not of its position.** `row.name` felt like a simple, safe tiebreaker. It isn't — it couples identifier stability to sort order, and any insertion at an earlier position silently invalidates every downstream identifier. Occurrence count is a property of the sorted content, not of where the content happens to land.
- **Silent data corruption in financial systems is the worst failure mode.** The bug produced valid-looking output: normal import counts, normal dashboard layout, plausible-looking numbers — just exactly 2x wrong. The only detection was a human noticing that Jan and Feb values (months that should never change) had changed. Build invariants that catch this class of bug automatically.
- **Idempotency tests are regression tests.** A test that re-imports the same CSV and asserts 0 added would have caught this bug immediately. The missing test was the root cause of the silent production failure.

---

## Phase A3.1 — Import Pipeline Architectural Cleanup

**Status:** Complete

### Problem

`import_fills` in `adapters/broker/tos/import_to_excel.py` contained an `if account is not None:` guard around the canonical column write (`_write_canonical_fill`). This meant calling `import_fills` without `--account` silently imported fills with empty canonical columns A–K — fills that were invisible to the derive step because the FIFO engine reads from those canonical columns. The Phase A1/A2 incremental scaffold (raw-only import in A1, canonical mapping added in A2) had leaked into the production API as a permanent footgun.

### Architectural Risk

- **Silent data loss.** A caller omitting `--account` would see `(N added, 0 skipped)` with no error, but those N fills would never appear in derived trades. No warning, no exception.
- **API design contract violation.** `account` is a single field (column I — the account identifier). It is not a gate on whether the fill is structurally valid. Tying field population to a separate parameter conflates two unrelated concerns.
- **Test coverage gap.** The `test_canonical_empty_without_account` test was asserting the broken behavior, reinforcing it as intentional.

### Design Decision

- **Remove the guard entirely.** `map_tos_row_to_fill` and `_write_canonical_fill` are now called unconditionally for every new fill row. The `account` parameter is passed through as-is: `None` leaves column I empty, any string value writes to column I.
- **No new parameters, no mode flags.** The fix is a deletion, not an addition. The Phase A1/A2 scaffold is removed from the production call path.
- **Update the test.** `test_canonical_empty_without_account` renamed to `test_canonical_populated_without_account` and assertion flipped: A–H and J–K must be populated even without account; only column I is None.
- **`/implement_plan` commit step added.** Discovered during this phase that `/implement_plan` had no commit step. Added: restore `settings.json`, verify only planned files are staged, stage explicitly by filename (never `git add .`), commit with conventional message. Prevents the settings.json contamination pattern and enforces scope at commit time.

### Outcome

- `import_fills` always populates canonical columns A–K regardless of whether `account` is provided.
- `account=None` leaves column I (account identifier) empty — no other behavior change.
- Phase A1 raw-only mode eliminated from the production call path.
- 215 tests passing; no regressions.
- `/implement_plan` governance command updated with explicit commit step and scope-enforcement gate.

### Skills Demonstrated

- API design: identifying and removing footguns (silent omission vs. explicit parameter)
- Invariant enforcement: canonical columns are always populated — `account` is data, not a gate
- Test inversion: flipping an assertion that was asserting broken behavior as correct
- Custom Claude Code slash commands: `/implement_plan` hardened with commit step

---

## Phase A4.1 — Governance & Dashboard Cleanup

**Status:** Complete

### Problem

Three categories of technical debt accumulated after Phase A4 shipped: (1) the branch policy stated that feature branches should be created from `integration`, but `integration` may contain unstable in-flight work from other agents — using `develop` as the baseline is safer and ensures new branches start from a verified stable state; (2) the two post-merge steps after a promotion PR (pull develop, run pytest) were printed as a human reminder with no command to automate them; (3) the dashboard showed Latest Day P/L but no trade count for that day, leaving the number context-free (was it 1 trade or 100?); (4) ten AC checkboxes across three COMPLETE phases were left unchecked because they required live pipeline verification that had since been completed but never formally recorded.

### Architectural Risk

- **Branching from integration.** If a second agent merges unstable in-flight code to integration, new feature branches started from integration inherit that instability. Develop is the stable staging branch — all code there has been promoted and tested.
- **Missing automation for post-merge steps.** Without a dedicated command, the two steps after a promotion merge (pull develop, run pytest) are easy to skip. Skipping them means develop could diverge from integration with failing tests and no one notices until the next phase.
- **Context-free dashboard metrics.** Latest Day P/L of +$250 means nothing without knowing if it came from 2 trades or 50. Missing trade count forces a manual workbook lookup that defeats the purpose of the dashboard.
- **Unchecked ACs in COMPLETE phases.** Unchecked boxes in completed phases signal unresolved work. Reviewers cannot distinguish "verified but not recorded" from "actually not verified," which undermines the governance model.

### Design Decision

- **Branch policy updated in 6 locations.** `CLAUDE.md` (branching policy + phase checklist), `.claude/commands/phase_start.md` (Step 3), `context/project_status.md` (two policy lines), `context/templates/PHASE_CHECKLIST.md`, `context/templates/PHASE_CHAT_KICKOFF_TEMPLATE.md`, and `scripts/scaffold_phase.py` (next-steps git command). PR target remains `integration` — only the baseline changes.
- **`/promote_done` command added.** Three-step automation: `git checkout develop && git pull`, `pytest -q`, and a confirmation message. Replaces a human reminder with a machine-enforced sequence.
- **Parallel `daily_count` dict in `write_dashboard()`.** Incremented in the same loop as `daily` P/L accumulation. Zero code path duplication. `Latest Day Trades (<date>)` row inserted immediately after `Latest Day P/L` row in the output. Test updated to assert both rows present with correct values.
- **AC checkboxes checked off directly.** Ten items across A3.1 (3), A3.2 (5 including the previously-checked pytest AC), and A4 (4 previously remaining) — all verified through actual pipeline runs and live data inspection. Checked off in a single commit with clear message.

### Outcome

- 6 files updated to reflect new branch policy — `develop` is now the consistent baseline across all documentation and tooling
- `/promote_done` command delivered and registered; post-merge finalization is one command, not two manual steps
- Dashboard now shows `Latest Day Trades (<date>)` immediately below `Latest Day P/L (<date>)` — trade count visible at a glance without opening the workbook
- All 10 deferred AC checkboxes formally recorded as verified; three COMPLETE phases (A3.1, A3.2, A4) now show fully checked AC sections
- 215 tests passing; 1 new assertion added for Latest Day Trades row

### Skills Demonstrated

- Governance tooling: identifying and closing process gaps in branching policy and post-merge automation
- Custom Claude Code slash commands: `/promote_done` added; `/phase_start.md` updated
- Dashboard instrumentation: adding context rows to Python-driven metrics output
- Technical debt clearance: systematic AC verification and documentation before next phase begins

---

## Phase WF5 — Settings Hook

**Status:** Complete

### Problem

Every Claude Code session accumulates session-specific `Bash(...)` allow entries in `.claude/settings.json` as commands are approved interactively. These entries were being committed to git, growing the file with stale, one-off commands from past sessions. More critically, the planned autonomous `run_phase.py` orchestrator (WF6) would run headlessly and commit these entries on every phase run — poisoning the file continuously with no human to intervene.

### Architectural Risk

- **Settings drift.** Each committed session entry is a stale artifact: it records a one-time command approval from a past session that will never be needed again in that exact form. Over time the file becomes noise.
- **Autonomous agent pollution.** `run_phase.py` (WF6) runs unattended. Without a guard, every autonomous phase run would commit ~10–15 new exact-match entries. After 5 phases the file would be unreadable.
- **Under-permissioned agents.** Clearing the allow list entirely would block autonomous runs — agents can't prompt for approval when running headlessly. The allow list must be curated but present.

### Design Decision

Two changes shipped together:

1. **`PreToolUse` hook.** Before any Bash call containing `git add` or `git commit`, the hook auto-runs `git restore .claude/settings.json`. This resets the file to its last committed state, stripping any session-accumulated entries before staging. The hook uses `$CLAUDE_TOOL_INPUT` (the Bash command JSON) and `$CLAUDE_CWD` (working directory) — both injected by Claude Code's hook runtime.

2. **Curated pattern-based allow list.** The 15 stale exact-match entries were replaced with 5 wildcard patterns: `Bash(git *)`, `Bash(pytest*)`, `Bash(python -m pytest*)`, `Bash(python scripts/*)`, `Bash(source .venv/bin/activate*)`. These cover every command the autonomous agent lifecycle needs without exact-command pre-commitment. Claude Code supports glob `*` wildcards in allow entries; space-before-`*` enforces word boundaries.

The two work together: the curated patterns are in the committed file, so they survive the hook's `git restore`. Session junk is stripped. Agents have what they need.

### Outcome

- `.claude/settings.json` stays clean across all future sessions and autonomous runs
- Autonomous agents (WF6+) have blanket approval for git, pytest, and project scripts — no approval prompts during headless runs
- 15 stale exact entries removed; 5 pattern entries + hook block committed intentionally
- 215 tests passing; no regressions (WF-track — no domain/adapter/schema changes)

### Skills Demonstrated

- Claude Code hooks: `PreToolUse` with Bash matcher and shell command runner
- Wildcard permission patterns in Claude Code `settings.json`
- Autonomous agent unblocking: designing the allow list for headless operation
- Custom Claude Code slash commands: `phase_start`, `phase_close` governance workflow

---

## Phase WF6 — Agent SDK Orchestrator

**Status:** Complete

### Problem

Every phase implementation required a human at the keyboard for the full session — triggering `/phase_start`, watching implementation run, and running `/phase_close`. The goal of "close your laptop and wake up to a PR" was stated but not wired up. WF5 cleaned `settings.json` and pre-approved command patterns; WF6 connects the pieces into a headless orchestrator that drives a full phase lifecycle unattended.

A secondary problem: spec content pasted into `/phase_start` existed only in the session's context window. After the session closed, the spec was gone — `run_phase.py` had no persistent spec to read as the implementation prompt.

### Architectural Risk

- **No unattended execution path.** Without an orchestrator script, autonomous operation required a human session at all times.
- **Spec captured nowhere.** A spec pasted into a conversation with `/phase_start` would be lost when the session ended. `run_phase.py` would fall back to the vague "implement per project_status.md ACs" prompt.
- **SDK API mismatch.** The strategic plan's draft used `hasattr(msg, "text")` for output extraction. The actual Agent SDK yields `AssistantMessage` objects with `content: list[ContentBlock]` — text lives in `TextBlock` instances. Wrong API = silent no output.

### Design Decision

**`scripts/run_phase.py`** — four-step async pipeline:
1. `phase_start` agent: runs `/phase_start` command (branch, scaffold, project_status stub)
2. `implement` agent: reads `NOTES.md` if `len > 100` chars (real spec), else falls back to project_status ACs
3. Hard pytest gate: `subprocess.run(["python", "-m", "pytest", "-q"])` — non-zero exit aborts with failure report written to `artifacts/logs/FAILED_<ID>_<ts>.md`
4. `phase_close` agent: runs `/phase_close` (career docs, COMPLETE heading, /pr, push)

Correct Agent SDK pattern: `isinstance(msg, AssistantMessage)` → iterate `msg.content` → `isinstance(block, TextBlock)` → `block.text`. `permission_mode="bypassPermissions"` for headless operation. 1 retry on transient failure.

**`/phase_start` step 5b** — spec capture: after scaffold, check for spec content in the current message (after args) or prior conversation message. If found, write verbatim to `NOTES.md`. `run_phase.py` reads it as the implementation prompt. No manual file creation needed.

### Outcome

- `python scripts/run_phase.py WF7 daily-analysis` drives a full phase lifecycle unattended
- `/phase_start` captures spec to `NOTES.md` automatically — no manual file creation
- Syntax verified; 215 tests passing; no regressions
- WF7 is the first phase that runs entirely via `run_phase.py`

### Skills Demonstrated

- Claude Agent SDK: async `query()`, `AssistantMessage`/`TextBlock` message iteration, `ClaudeAgentOptions`
- Autonomous pipeline design: spec → branch → implement → test gate → closeout
- Custom Claude Code slash commands: `/phase_start` step 5b spec capture
- Python asyncio: structured error handling, failure reports, log streaming

---

## Phase WF7 — Daily Analysis Command

**Status:** Complete

### Problem

After each trading session, extracting meaningful performance metrics required manually inspecting the journal workbook — cross-referencing timestamps, computing cumulative P&L by hand, identifying drawdown windows, and assembling qualitative context. There was no persistent, queryable record of daily analysis. Future commands like `/weekly_review` and `/performance_trends` had no data source to read from.

### Architectural Risk

- **No persisted daily intelligence.** Without structured per-day artifacts, any trend analysis would have to re-derive metrics from raw fill data on every run — expensive and error-prone.
- **Qualitative observations not captured anywhere.** Session-level insights about directional bias, chasing, sizing discipline, and stopping point quality exist only in the trader's memory unless explicitly recorded.
- **numpy bool serialization.** Comparison operators over pandas/numpy arrays return `numpy.bool_`, which Python's `json.dumps` cannot serialize. Required explicit `bool()` casts at all boolean assignment points.

### Design Decision

- **Single-command daily intelligence.** `/daily_analysis --date YYYY-MM-DD` reads `trades_derived`, computes all quantitative metrics in one Python script, generates qualitative observations using Claude's reasoning over the trade list, and saves both `YYYY-MM-DD.json` and `YYYY-MM-DD.md` to `artifacts/trading_analysis/`.
- **Two-layer output.** Machine-readable JSON (schema-stable, queryable by future commands) + human-readable Markdown (verbatim copy of printed summary). Both artifacts are saved atomically at the end of each run.
- **Cumulative P&L as the analysis backbone.** All session-level metrics (drawdown, run-up, day high/low, went-positive) are derived from the chronological cumulative P&L series rather than individual trade P&L, which gives a faithful picture of how the session unfolded.
- **Max drawdown root-cause attribution.** The worst single trade within the peak-to-trough window is identified and reported by name, side, quantity, entry/exit, and time — turns an abstract number into an actionable insight.
- **Qualitative observations generated by Claude.** Directional bias, chasing detection, discipline notes, and a two-sentence verdict are generated by Claude reasoning over the `_trade_list` (excluded from the final JSON). This is the first command that combines deterministic Python computation with AI-generated interpretation.
- **Opening range analysis.** Trades in the 6:30–7:00 PST window are isolated; drawdown concentration and ORB setup appearance are flagged, quantifying whether early-session behavior drove the day's performance.

### Outcome

- `.claude/commands/daily_analysis.md` — fully specified 5-step command
- `artifacts/trading_analysis/YYYY-MM-DD.json` — machine-readable metric artifact with stable schema
- `artifacts/trading_analysis/YYYY-MM-DD.md` — human-readable session summary
- Metrics script validated against 2026-03-13 live data: 13 trades, net +$166.32, drawdown $98.03, run-up $193.69, both oversized positions profitable (+$116.75, +$149.44)
- No-trades path confirmed: `{"no_trades": true}` for today's date (no active session)
- Foundation for `/weekly_review` and `/performance_trends` commands (future phases)

### Skills Demonstrated

- Trading performance analytics: cumulative P&L series, peak-to-trough drawdown, trough-to-peak run-up, opening range isolation, oversized position tracking
- Mixed Python + AI analysis: deterministic computation for quantitative metrics; Claude reasoning for qualitative observations
- Dual-format artifact output: schema-stable JSON + Markdown for human consumption
- numpy serialization safety: explicit `bool()` casts to prevent `json.dumps` failures on boolean comparisons

---

## Phase WF8 — Daily Intelligence Enhancement

**Status:** Complete

### Problem

The `/daily_analysis` command lacked forward-looking output (no action items for the next session, no self-assessment of whether discipline improved). There were also no commands for weekly roll-up analysis or pre-market morning briefs. Historical trading data had no JSON artifacts, preventing any retroactive trend analysis. And `run_phase.py` had no way to inject a spec file directly from disk, requiring manual NOTES.md setup for each headless phase run.

### Architectural Risk

- **No continuity signal.** Without `discipline_improved` or `tomorrow_action_items`, each daily analysis was self-contained with no connection to the next session. The feedback loop existed in the report but not in the system.
- **Missing weekly layer.** `/daily_analysis` produced per-day artifacts but no aggregation layer existed. Day-of-week and directional patterns were invisible without manual aggregation.
- **Cold-start gap.** `backfill_analysis.py` didn't exist, so all historical trading dates had no JSON artifacts. The weekly and morning-report commands depended on prior JSON being present.
- **Spec injection coupling.** `run_phase.py` assumed NOTES.md was always pre-written by a human; there was no way to pass a spec file path directly, breaking the pattern for pure-headless runs from external spec files.

### Design Decision

- **Two new qualitative fields on daily_analysis.** `discipline_improved` (Yes/No/N/A) added a self-assessment layer by comparing the current session to the most recent prior JSON artifact. `tomorrow_action_items` (list of 1–3 strings) provided explicit carry-forward action items derived from the session's worst patterns.
- **`/weekly_analysis` — JSON-driven aggregation.** Reads all `artifacts/trading_analysis/YYYY-MM-DD.json` files for a target week. Computes day-of-week breakdown, long/short direction profitability, OR activity rollup, and discipline metrics. On Fridays adds a Claude-generated Week Wrap section.
- **`/morning_report` — Telegram-ready pre-market brief.** Loads the most recent prior-day JSON and generates a concise plain-text brief with key flags (chasing, oversized positions, discipline regression) and a generated Focus sentence. Saved to `artifacts/morning_reports/YYYY-MM-DD.txt`.
- **`backfill_analysis.py` — quantitative-only JSON backfill.** Identical computation to `daily_analysis.md` Step 2, run offline across all historical dates. Observations set to null (qualitative fields require LLM reasoning). Idempotent by default; `--force` to overwrite. Processed 46 historical dates on first run.
- **`--spec-file` in `run_phase.py`.** Added `argparse`-based CLI with optional `--spec-file <path>` argument. When provided, reads the spec file and writes it to the phase's NOTES.md before the implement step. Backward compatible — positional args unchanged.

### Design Decision (additions after initial close)

- **`avg_win` / `avg_loss` per side in `daily_analysis`.** Added to the `side_stats()` computation and JSON schema. Splits winning vs. losing trades per direction, making per-side edge quality visible alongside total P&L.
- **Expectancy in `/weekly_analysis`.** Added a new Expectancy section computing `(win_rate × avg_win) + (loss_rate × avg_loss)` directly from `trades_derived` in `journal.xlsx` — not from daily JSONs, since backfill artifacts lack `avg_win/avg_loss`. Weekly mode scopes to the week's session dates; `--all-time` mode uses the full trade history.
- **`--all-time` flag for `/weekly_analysis`.** Enables all-time aggregation across every available JSON artifact, with day-of-week P&L rollup and full expectancy computation. Named artifact: `all-time-YYYY-MM-DD.md`.
- **Human-AI collaboration boundary design.** Diagnosed a silent journal data corruption bug (TOS timezone export change PT→ET caused 0/5,251 fill deduplication matches). Designed the governance model for phase execution: protected-branch merges as the human authorization gate; everything else (including `gh pr create`) automated. Documented in persistent memory for future sessions.

### Outcome

- 3 new/updated slash commands: `daily_analysis.md` (extended with avg_win/avg_loss + expectancy), `weekly_analysis.md` (new, with --all-time flag), `morning_report.md` (new)
- 1 new script: `scripts/backfill_analysis.py` — processed 46 historical trading dates in first run, 0 errors
- `run_phase.py` accepts `--spec-file`; verified via `--help | grep spec-file`
- Caught and diagnosed silent journal duplication bug (timezone-induced fill_id collision); restored journal without data loss; imported 3/19 session correctly
- All 215 tests passing (WF-track; no new tests required)

### Skills Demonstrated

- Custom Claude Code slash commands: weekly aggregation across JSON artifacts, expectancy computation, Telegram-format output generation
- Quantitative backfill engineering: idempotent script processes all historical dates from journal.xlsx
- CLI design: argparse integration into existing asyncio orchestrator with backward-compatible positional args
- AI-augmented feedback loops: `discipline_improved` and `tomorrow_action_items` create session-to-session continuity signal
- Data pipeline forensics: diagnosed timezone-induced SHA-256 fill_id collision from first principles; identified Net Price precision as a second independent source of deduplication failure
- Human-AI governance design: defined automation boundary (protected-branch merge = human gate), established persistent memory workflow patterns

---

## Phase A4.2 — fill_id Normalization

**Status:** Complete

### Problem

`compute_fill_id` hashed raw TOS CSV column strings verbatim. Two independent sources of instability were identified:

1. **Timezone drift:** TOS exports `Exec Time` in the user's local timezone. Moving from Pacific Time to Eastern Time shifted every timestamp string by 3 hours (e.g., "06:32:31" → "09:32:31"), changing every SHA-256 hash. On the next `/daily_update`, 0 of 5,290 existing fills were recognized as duplicates — the entire journal would have been silently re-imported and all P/L figures doubled.
2. **Net Price precision drift:** TOS changed the decimal precision of `Net Price` between export sessions (e.g., "445.76667" → "445.7667"). This produced 221 additional fill_id mismatches independent of the timezone issue.

Both failures were silent — the pipeline would complete successfully with 0 errors while corrupting the journal.

### Architectural Risk

- **Silent double-counting.** All existing trades would be derived twice — P/L, win rate, and all dashboard metrics would report incorrect inflated figures with no error or warning.
- **Irreversibility without backup.** Once corrupted fills were written and trades re-derived, recovering the journal required restoring from backup and re-running the pipeline. Any fills added after the corruption point would need to be re-identified and re-imported.
- **Future instability.** Without the fix, every future timezone or export format change would produce the same class of failure. The deduplication guarantee was a false invariant.

### Design Decision

- **UTC normalization before hashing.** `compute_fill_id` now parses `Exec Time` using the supplied `source_tz` (IANA timezone), converts to UTC, and formats as ISO 8601 (`YYYY-MM-DDTHH:MM:SSZ`) before including in the hash. Same physical moment always produces the same fill_id regardless of which timezone TOS used at export time. Falls back to raw string on parse failure — never crashes.
- **4dp rounding for numeric fields.** `Price` and `Net Price` are rounded to 4 decimal places (`f"{float(val):.4f}"`) before hashing. Absorbs TOS precision changes across export sessions. Falls back to raw string on parse failure.
- **`--source-tz` propagated through the pipeline.** `import_fills`, `run_daily_update.py`, and `update_journal_from_export.py` all accept `source_tz` (default `"America/Los_Angeles"`). One flag at the CLI entry point; no hidden defaults anywhere in the chain.
- **One-time migration script.** `scripts/migrate_fill_ids.py` recomputes all 5,251 existing fill_ids using `source_tz="America/Los_Angeles"` (the timezone under which they were originally imported). A NaN representation mismatch between openpyxl (`None`) and pandas (`float('nan')`) was caught during validation and fixed before the migration ran successfully. Preserves continuity: a fresh import of the same fills with `source_tz=PT` will still match all existing records. Run once, then discarded.

### Outcome

- 3 source files modified: `import_to_excel.py` (core fix), `run_daily_update.py`, `update_journal_from_export.py` (CLI threading)
- 1 new script: `scripts/migrate_fill_ids.py` — ran successfully; "Migrated 5251 fill_ids"
- 3 new test cases added: timezone normalization (same moment PT vs ET → same fill_id), precision normalization (445.76667 vs 445.7667 → same fill_id), malformed Exec Time fallback (no exception)
- 218 tests passing
- Journal integrity verified: fill_id stability now holds across timezone and precision changes

### Skills Demonstrated

- Root cause analysis: traced silent deduplication failure to SHA-256 hash sensitivity to raw string representation; identified two independent failure modes (timezone + precision) from first principles
- Data pipeline forensics: used hash comparison on pre/post import snapshots to diagnose the corruption vector before it caused data loss
- Defensive engineering: UTC normalization + numeric rounding + graceful fallback — each individually fails safe; combination eliminates the entire class of instability
- Migration design: one-time script with backward-compatible `source_tz` parameter preserves continuity between old and new fill_id computation
- Test design: property-based assertions (same moment = same hash; same price = same hash; malformed input = no exception) rather than value-based assertions for future stability

---

## Phase A4.3 — Day-Bounded FIFO & Content-Based Deduplication

**Status:** Complete

### Problem

A YTD catch-up import covering 3/19–3/28 re-exported historical fills with slightly different `Net Price` precision (e.g., `448.66667` vs `448.665`). After A4.2's 4-decimal-place rounding, these still hashed differently and bypassed fill_id deduplication — 163 duplicate fills were imported as new records, creating phantom day-end position imbalances across 24 dates. The FIFO engine, which carried positions across calendar day boundaries, propagated these imbalances forward: by March, the running TSLA position reached -344 and never returned to zero — `derive_trades()` emitted 0 March trades. The journal dashboard was stuck at 2026-02-27.

The `validate_daily_flat` gate surfaced the symptom as a hard abort, blocking all trade derivation until the root cause was resolved. Initial diagnosis pointed at FIFO cross-day carry-over; the deeper failure was in the deduplication layer.

### Architectural Risk

- **Deduplication sensitivity to float precision.** The fill_id hash includes `Net Price` rounded to 4dp. TOS re-exports the same fill with different decimal precision across YTD exports — `448.66667` and `448.665` round to `448.6667` and `448.6650` respectively: different at 4dp, same fill. This creates a class of silent duplicate imports that no existing safeguard detected.
- **Cross-day FIFO amplification.** The deduplication failure alone would have produced a small imbalance. The FIFO engine's cross-day position carry-over turned 163 phantom fills into a cascading month-long corruption. The two layers compounded: each layer was individually non-obvious; together they produced complete derivation failure.
- **Diagnostic misleading.** `validate_daily_flat` correctly identified the symptom (day-end residuals) but its error message pointed at the FIFO engine, not the deduplication layer — misdirecting initial root cause analysis.

### Design Decision

**Primary fix: content-based secondary deduplication in `import_fills()`.** After the fill_id check, a second deduplication pass computes a content key using all identifying columns except `Net Price` (excluded) and `Unnamed: 0` (always NaN). If a CSV row's content key matches an existing journal fill with the same occurrence count, the row is skipped as a duplicate. This is additive — the fill_id check runs first; the content key check is a fallback. No fill_ids are changed; no migration required.

**Safety net: day-bounded FIFO in `derive_trades()`.** At each calendar day boundary, any open positions from the previous day are logged as warnings and cleared. This prevents future deduplication failures or broker retroactive corrections from cascading across months. If both fixes are correct, this never triggers.

**`validate_daily_flat` downgraded from fail-closed to warn-only.** The structural fix in the FIFO engine handles residuals at their source. The gate's purpose changed from blocking to diagnostic: it still prints full residual output for visibility, but the pipeline continues.

### Outcome

- 223 tests pass (218 existing + 2 new `TestContentDedup` cases + 3 new `TestDayBoundedFIFO` cases)
- Journal restored to accurate state: 2,229 pre-3/25 trades matching the known-good reference journal exactly (net P/L -$1,639.51 vs reference -$1,639.51); 77 new trades for 3/25–3/27
- Content dedup confirmed: re-importing the same YTD CSV adds 0 fills (185 fills added on first clean run, 0 on re-run)
- Daily flat check passes with no residual warnings after cleanup
- System is resilient to future TOS Net Price precision drift and retroactive corrections

### Skills Demonstrated

- Two-layer root cause analysis: identified that the presenting symptom (FIFO cascade) had a deeper origin (deduplication precision failure) — initial hypothesis about the FIFO engine was correct but incomplete
- Distinguishing primary fix (eliminate the root cause) from safety net (contain the damage if root cause recurs); implemented both without conflating them
- Deduplication design: secondary content key that is robust to float precision noise without invalidating existing fill_ids or requiring a migration pass
- Quantitative validation: compared 2,229 trades and net P/L against known-good reference journal to confirm accuracy, not just pipeline success

---

## Phase WF9 — Monthly Analysis Command

**Status:** Complete

### Problem

The trading intelligence system had daily (`/daily_analysis`) and weekly (`/weekly_analysis`) views but no monthly aggregation layer. Monthly P&L is the primary unit for measuring progress toward steady income: individual days and weeks have too much variance to assess trend. Without a monthly view, the system had no way to surface cumulative patterns, compare progress month-over-month, or flag outlier days that distort the headline number.

### Architectural Risk

- **Outlier distortion.** A single catastrophic loss day can dominate the monthly P&L number and mask otherwise improving behavior. Without an outlier-capped view, the raw total misrepresents the underlying pattern.
- **Deceptive week-on-week variance.** Monthly totals can look reasonable while hiding a high-variance week-by-week pattern that signals inconsistency rather than improvement. Without a week-by-week breakdown, the monthly view is incomplete.
- **Prior-month comparison dependency.** Comparing against the prior month requires parsing a pre-existing artifact. If the artifact format drifts or the parse logic is fragile, the comparison silently falls back to "(no prior month data)" — correct but not useful.

### Design Decision

- **Python loader for all quantitative metrics.** A self-contained Python block runs via the Bash tool, loading daily JSON artifacts for the target month, computing all metrics (total P&L, win/loss days, direction profitability, expectancy from journal, week-by-week ISO groupings, outlier-capped P&L, discipline counts), and printing JSON for Claude to consume. No live data — all metrics come from saved artifacts.
- **Outlier-capped P&L as a mandatory lens.** Loss days are floored at -$250. Both raw and capped totals are always shown with the delta and count of days that hit the cap. When delta > $200, the Month Wrap explicitly calls it out.
- **Regex-based prior month parsing.** The prior month artifact is parsed with targeted regex patterns for P&L, avg daily, and chasing rate fields. On parse failure, the section gracefully renders "(no prior month data)" without crashing.
- **ISO week grouping.** Week-by-week breakdown uses Python's `date.fromisocalendar()` to correctly handle weeks that span month boundaries.
- **Opening range P&L breakdown (Option A + B).** The OR window (6:30–7:00 PST) is isolated to show gross loss, gross win, and net P&L for the month — not just a binary "concentrated" flag. `/daily_analysis` was updated to persist `or_total_loss`, `or_total_win`, and `or_net_pnl` in the artifact going forward (Option A). A journal-query fallback computes the same values retroactively for months predating the change (Option B), so no historical re-runs are required.

### Outcome

- `.claude/commands/monthly_analysis.md` created with all 5 steps (argument parsing, Python metrics loader, Claude reasoning, formatted output, artifact save)
- Outlier-capped P&L section always present; $200+ delta triggers explicit outlier flag in Month Wrap
- Week-by-week breakdown with ISO week boundaries rendered correctly
- Prior month comparison reads `artifacts/monthly_analysis/YYYY-MM.md` when available; falls back gracefully
- Opening Range Analysis section: OR Gross Loss, OR Gross Win, OR Net P&L, OR Drawdown Concentrated days — with fallback note when computed via journal rather than artifact
- `.claude/commands/daily_analysis.md` updated: `opening_range` artifact block now includes `or_total_loss`, `or_total_win`, `or_net_pnl`
- March 2026 verified: OR Net P&L = -$622.06 on -$4,978 gross losses / +$4,356 gross wins across 17/18 concentrated days
- Artifacts saved to `artifacts/monthly_analysis/YYYY-MM.md` after each run

### Skills Demonstrated

- Intelligence hierarchy design: completing the daily→weekly→monthly analysis stack as a cohesive system
- Claude Code custom slash commands: designed Python loader + Claude reasoning + formatted output as a numbered-step command following the established pattern
- Outlier analysis: outlier-capped P&L as a distinct analytical lens rather than simple total; delta surfacing when the distortion is material
- ISO week arithmetic: correct cross-month boundary week grouping using `date.fromisocalendar()`
- Artifact-to-artifact chaining: monthly artifact parsed by next month's run for prior-month comparison
- Backwards-compatible schema evolution: Option A (new artifact fields) + Option B (journal fallback) pattern avoids requiring historical re-runs while giving clean data going forward

---

## Phase WF10 — Daily Reminder Command

**Status:** Complete

### Problem

The trading intelligence system had single-session analysis (`/daily_analysis`), weekly aggregation (`/weekly_analysis`), and pre-market briefing (`/morning_report`) — but no persistent behavioral coaching layer. A pre-session reminder synthesizing patterns across the last N sessions was missing. The distinction matters: `/morning_report` tells you what happened yesterday; `/daily_reminder` tells you what you keep doing wrong across many sessions, with violation-rate evidence to support the urgency of each rule.

Three hardcoded behavioral rules existed informally (direction limit, size gate, opening range) but had no place in the system where their violation rates were tracked and presented before each session.

### Architectural Risk

- **Evidence-free reminders.** A reminder without violation-rate evidence reads as a motivational note rather than a data-backed alert. Without quantifying "chasing in 5 of 6 known sessions (83%)", the CRITICAL/WARNING/OK tier has no grounding.
- **Qualitative data scarcity.** Not all sessions have qualitative data (`verdict`, `tomorrow_action_items`). A loader that only counted qualitative sessions would misrepresent the true violation rate. Sessions with quantitative-only data must contribute to rate denominators.
- **Telegram format constraints.** Lines must be ≤60 characters and plain text. Markdown symbols must be absent. Section headers must be ALL CAPS. These constraints must be enforced by the command's generation instructions, not by post-processing.

### Design Decision

- **Dual session counting.** The Python loader distinguishes sessions with qualitative data (contribute to `action_items_all` and `verdicts_all`) from sessions with quantitative-only data (contribute to violation-rate denominators). All sessions contribute to chasing and OR drawdown rates; only sessions with qualitative data contribute action items and verdicts.
- **Hardcoded verbatim sections.** The CHASING DEFINITION and all 3 STANDING RULES are hardcoded as literal text blocks in the command. No reasoning or paraphrasing permitted — the exact wording is fixed and reproducible across every run.
- **CRITICAL/WARNING/OK tiers with evidence citations.** For each rule, the violation rate is computed from the loaded metrics and classified (>60% CRITICAL, 30–60% WARNING, <30% OK). Each alert line cites the most recent concrete example from `action_items_all` or `verdicts_all` — or omits the example line if none exists. Fabricated examples explicitly prohibited.
- **TODAY'S FOCUS distilled from most recent verdict.** The command extracts the most actionable clause from the most recent `verdict` field if present, falling back to the highest-violation rule. Creates a 1-sentence coaching anchor ≤60 chars.

### Outcome

- `.claude/commands/daily_reminder.md` created with all 4 steps
- Python loader correctly distinguishes qualitative vs quantitative sessions; all 5 output sections always present
- CHASING DEFINITION and 3 STANDING RULES hardcoded verbatim; not subject to Claude paraphrase
- CRITICAL/WARNING/OK tiers computed from loaded metrics; CRITICAL alerts sorted first
- Plain-text format, ≤60 chars per line, ALL CAPS headers — Telegram-paste ready
- Artifacts saved to `artifacts/daily_reminders/TARGET_DATE.txt`

### Skills Demonstrated

- Claude Code custom slash commands: Python data loader + hardcoded verbatim sections + Claude-generated PATTERN ALERTS + artifact save as a four-step command
- Behavioral coaching system design: distinguishing single-session reporting from cross-session pattern detection; hardcoded rules as invariants that cannot drift between runs
- Quantitative evidence anchoring: CRITICAL/WARNING/OK tier classification from real violation-rate data rather than subjective assessment
- Dual session accounting: sessions without qualitative data still counted in rate denominators — prevents denominator shrinkage that would exaggerate violation rates

---

## Phase A5 — Schwab API / TOS Pull

**Status:** Complete

### Problem

Every daily pipeline run required a manual step: download a CSV account statement from TOS/Schwab, place it at `data/input/raw_export.csv`, then trigger the update. This was the last remaining human-in-the-loop step before a fully automated daily workflow. Additionally, options fills were imported and stored in `fills_clean` but silently skipped by the FIFO engine — with no path to ever processing them because the TOS CSV lacked the data resolution needed for setup classification.

A second dependency existed: A6 (Tagging & Rule Compliance) requires intraday 1-min OHLCV bar data to auto-compute `setup_tag` (ORB, VWAP reclaim, countertrend, momentum). This data could only come from a live API connection.

### Architectural Risk

- **fill_id collision between CSV and API fills.** The existing `fill_id` scheme uses SHA-256 hashes of CSV content. API fills have no equivalent CSV row — computing a hash over API response fields would produce different IDs for the same fill depending on which path imported it, breaking idempotent deduplication on re-import. A parallel ID namespace was needed.
- **CSV adapter preservation.** Replacing the existing TOS CSV adapter entirely would break all existing fill_ids (recomputed from scratch), corrupt the deduplication table, and force a full journal rebuild. The CSV path had to remain intact as a functional fallback while the API path was added in parallel.
- **`import_fills()` coupled to CSV parsing.** The existing entry point took a `csv_path: Path` — not callable with pre-built `Fill` objects. Adding `import_fills_from_objects()` as a second entry point sharing the core dedup/write logic avoided modifying any existing idempotent import logic.
- **Token security.** OAuth refresh tokens must never be committed. A `config/schwab_config.template.json` documents required `.env` keys without containing values; `schwab_auth.py` handles the one-time browser auth exchange and prints the refresh token for the user to add to `.env` manually.

### Design Decision

- **`fill_id = schwab_<activityId>`.** Schwab's `activityId` is a broker-assigned stable identifier — more reliable than a content hash. Prefixing with `schwab_` creates a collision-free namespace that coexists with existing SHA-256 fill_ids in the same `fills_clean` sheet.
- **`import_fills_from_objects()` as new entry point.** Accepts `list[Fill]` directly, skips CSV parsing, writes canonical A–K columns and `fill_id` column (L). No raw columns written (no CSV row to preserve). All existing dedup logic preserved unchanged.
- **CSV fallback via env gate.** `run_daily_update.py` checks `SCHWAB_CLIENT_ID` at runtime. If set → Schwab API path. If absent → CSV path with explicit warning. No flag required; the environment dictates the path automatically.
- **Bar data saved before consumption.** `schwab_fetch_bars.py` saves raw API response to `artifacts/market_data/YYYY-MM-DD/<SYMBOL>_1min.json`. Satisfies CLAUDE.md deterministic replay invariant: A6 never re-fetches live data during analysis.

### Outcome

- `adapters/broker/schwab/` package: `oauth_client.py`, `api_client.py`, `transaction_mapper.py`
- `scripts/schwab_auth.py` — one-time browser OAuth exchange; prints refresh token
- `scripts/schwab_fetch_fills.py` — daily fill fetch with `--date`, `--since`, `--dry-run` flags
- `scripts/schwab_fetch_bars.py` — 1-min OHLCV bar fetch saved to `artifacts/market_data/`
- `import_fills_from_objects()` added to `import_to_excel.py`; 0 changes to `import_fills()`
- `run_daily_update.py` updated: Schwab path when creds present, CSV fallback otherwise
- `config/schwab_config.template.json` documents `.env` setup steps
- `requests>=2.28` added to `pyproject.toml` dependencies
- 28 new tests; 251 total passing
- Phase renaming committed: A5=Schwab, A6=Tagging, A7=Analytics, A8=MCP; backlog section added to `project_status.md`

### Skills Demonstrated

- OAuth 2.0 implementation: authorization code flow, token caching, refresh lifecycle, secure credential management via `.env`
- Parallel adapter pattern: added new API adapter alongside existing CSV adapter without modifying any existing logic; backward-compatible by design
- Idempotent import extension: `import_fills_from_objects()` shares all dedup logic with `import_fills()` via clean separation of CSV parsing from write logic
- Broker-assigned ID strategy: `schwab_<activityId>` namespace prevents collision with existing SHA-256 fill_ids while being more stable than content hashes
- Deterministic replay discipline: bar data saved to artifacts before A6 consumption — live API never called during analysis
- Test design: 28 tests covering mapper, OAuth client, error paths, idempotency, and determinism — all with mocked HTTP (no real API calls in CI)

---

## Phase A5.1 — Dashboard Gross P/L, Commissions, and Fees

**Status:** Complete

### Problem

After A5 (Schwab API), the daily pipeline began capturing regulatory fees (SEC fee + FINRA TAF) that were absent from TOS CSV exports. The journal dashboard showed net P/L, which now differed visibly from TOS "P/L Day" (gross). Users saw $172.04 on the dashboard vs $217.82 on the broker app — a $45.77 discrepancy with no explanation.

### Architectural Risk

- **Silent confusion.** A mismatch between the dashboard and broker app with no breakdown makes it impossible to verify correctness — users assume a bug when the difference is actually regulatory fees.
- **Historical invisibility.** Prior to A5, fees were $0 for all fills (TOS CSV doesn't export them). The discrepancy only appeared once Schwab API data was live, making it feel like a regression.

### Design Decision

- **Three new rows added to the Latest Day section:** Gross P/L, Commissions, Fees — each computed per day from `t.gross_pnl`, `t.total_commission`, `t.total_fees`. Net P/L row preserved unchanged.
- **Order:** Gross → Commissions → Fees → Net P/L → Trade Count. Each row is independently interpretable; the net row is the sum of the above three.
- **`daily_commission` dict added** alongside existing `daily_gross` and `daily_fees`. Commissions capture options per-contract charges; fees capture regulatory costs (both appear in Schwab API fills).

### Outcome

- Dashboard now shows four rows per latest day: Gross P/L, Commissions, Fees, Net P/L
- Discrepancy between journal and broker app is fully explained and transparent
- 251 tests passing; no logic changes to FIFO derivation, import, or dedup

### Skills Demonstrated

- Root cause analysis: distinguished gross vs net P/L mismatch from potential data bugs; confirmed via per-trade sum reconciliation
- Backward-compatible extension: new dashboard rows added without changing any existing row labels, positions, or values

---

## Phase WF11 — WF Cleanup Bundle

**Status:** Complete

### Problem

Two infrastructure gaps slowed autonomous operation: (1) the `/daily_update` slash
command still pointed at the old CSV-only pipeline script (`update_journal_from_export.py`),
bypassing the Schwab auto-select logic added in A5 — users had to manually call
`run_daily_update.py` to get the Schwab path; (2) `run_phase.py` logged no per-step
timing, making it impossible to know how long phase_start, implement, pytest, or
phase_close took without external timers.

### Design Decision

Bundle three small WF-track improvements into one phase to ship atomically without
per-item branch overhead. Rewrite `/daily_update` to call `run_daily_update.py` directly —
the script already contains all path-selection logic, so the command becomes a thin
wrapper: detect Schwab vs CSV via `SCHWAB_CLIENT_ID` env check, pass `--csv` flag only
when needed. Add timestamp injection at the `run_agent()` level in `run_phase.py` so
every stage — including the pytest gate — gets `[started HH:MM:SS]` and
`[elapsed Xm Ys]` without duplicating logic. Backlog entries for weekly/monthly JSON
sidecars recorded in `project_status.md` while the branch is live.

### Outcome

- `/daily_update` now auto-selects Schwab when `SCHWAB_CLIENT_ID` is set; falls back to
  `--csv data/input/raw_export.csv`; stops with actionable error + remediation steps
  when neither is available. No change to `run_daily_update.py` — command wiring only.
- `run_phase.py` logs start time and elapsed for each of the 4 stages (phase_start,
  implement, pytest gate, phase_close). Time-to-phase-close is now visible in every log.
- `project_status.md` backlog updated: per-step timestamps marked done, JSON sidecar
  items added, WF11 launchd entry renamed WF12.
- 251 tests passing; no logic changes, no regressions.

### Skills Demonstrated

- Claude Code custom slash commands — rewrote `/daily_update` to use Schwab-aware pipeline
- Agent SDK observability — injected per-step timing into autonomous orchestrator
- Minimal-footprint WF-track execution — 3 changes, 0 test modifications, 0 domain touches

---

## Phase A5.2 — Options Tracking

**Status:** Complete

### Problem

Options fills were already stored in `fills_clean` alongside stock fills, but were silently excluded from all reporting. The dashboard showed no options activity — contracts traded, premium collected or paid, and net premium for the latest session were all invisible. Every daily run printed "Options fills stored; not derived" as a placeholder rather than surfacing actionable data.

### Architectural Risk

- **Silent blind spot.** Options premium is real cash flow that affects daily P/L. Hiding it from the dashboard means a session that collected $300 in premium looked identical to one that didn't.
- **No per-contract FIFO possible.** The raw fill data does not include the full option symbol (strike, expiry, type) — only a bare ticker. Per-contract cost basis tracking is not feasible without it. Attempting it would require guessing symbol components and producing unreliable numbers.
- **Multiplier correctness.** Options premiums are per-share; each contract covers 100 shares. Missing the 100x multiplier would produce numbers off by a factor of 100 with no visible indication.

### Design Decision

- **Cash flow basis with 100x multiplier.** Each options fill's net cash flow = `side_sign × price × quantity × 100 − commission − fees`. SELL = positive inflow; BUY = negative outflow. Labeled clearly as "cash flow basis" — not P/L, not cost basis.
- **`raw_spread` field added to Fill dataclass.** `Optional[str] = None` — backward-compatible. `fill_reader.py` now populates it on every Fill regardless of `stock_only` mode. Options filtering in `run_daily_update.py` uses this field: any fill where `raw_spread` is not "STOCK" is treated as an options fill.
- **`write_dashboard()` accepts `options_fills=None`.** Appends a new "Options (cash flow basis)" section with 3 rows only when options fills are provided: Contracts Traded (all-time count), Net Premium (all-time net cash flow), and Latest Day Net Premium (most recent calendar day with options activity). Default `None` preserves full backward compatibility.
- **No FIFO, no per-contract tracking.** Deliberately deferred until the full option symbol is available in fill data. The current section is clearly scoped to what can be computed accurately.

### Outcome

- Dashboard now shows Options Contracts Traded, Options Net Premium (all-time), and Options Latest Day Net Premium
- Options activity visible for the first time in any reporting surface
- Full backward compatibility: no schema migration, no journal rebuild, no existing test changes
- 251 tests passing

### Skills Demonstrated

- Python dataclass extension with backward-compatible optional fields
- Duck-typed adapter pattern: `write_dashboard()` accepts any iterable of Fill-like objects, no interface changes required
- Financial data normalization: per-share → per-contract premium with explicit multiplier and sign logic
- Deliberate scope limitation: recognized what cannot be computed accurately (per-contract FIFO) and built only what can be (cash flow totals)

---

## Phase A5.3 — Schwab OAuth Refresh Token Persistence

**Status:** Complete

### Problem

The daily pipeline (launchd, 13:15 PST) failed on 2026-04-10 with an OAuth 401 because the Schwab refresh token in `.env` expired after 7 days. Schwab's token endpoint returns a new `refresh_token` on every successful refresh, but `oauth_client.py` never saved it back — each run consumed the same stale token until the chain broke entirely.

### Architectural Risk

- **Silent expiry.** The daily pipeline runs unattended. A stale token means a silent failure with no fills pulled and no alert — the journal simply stops updating.
- **No recovery path.** Once the refresh token chain breaks, re-authorization requires a full browser OAuth flow (scripts/schwab_auth.py). This cannot be automated.
- **Footgun for future callers.** If `from_env()` did not wire through `env_path`, new callers would need to know to pass it explicitly. Missing it silently would mean persistence never fires.

### Design Decision

- **`dotenv.set_key()` after each successful refresh.** After `_refresh_access_token()` sets the new access token, it checks for `refresh_token` in the response, then calls `dotenv.set_key(str(self._env_path), "SCHWAB_REFRESH_TOKEN", data["refresh_token"])` iff `env_path` is set and the file exists. The token chain is now self-renewing on every pipeline run.
- **`env_path` threaded through `__init__` and `from_env()`.** `from_env()` resolves the repo root `.env` by default (`Path(__file__).resolve().parents[3] / ".env"`). Callers can override for testing. No magic global path lookups.
- **Fail-safe guards on persistence.** `set_key` is only called if `env_path` is not None AND the file exists. Missing file or no `env_path` silently skips persistence — never raises. This preserves backward compatibility for callers who don't use `.env`.

### Outcome

- Token chain is now self-renewing: each pipeline run updates `.env` with the latest refresh token before it can expire
- 5 new unit tests: set_key called, set_key not called (no token in response), set_key not called (env_path=None), set_key not called (file missing), from_env wires env_path correctly
- Zero regressions; all pre-existing tests pass
- Fix deployed directly to the feature branch, same-day response to production failure

### Skills Demonstrated

- Secure credential lifecycle management: rotating tokens persisted safely to `.env` without secrets touching logs or git
- Defensive API design: guards against missing file, missing env_path, and missing key in response — all silent, never raise
- Test-driven patch: 5 edge-case unit tests written alongside the fix, covering every guard branch
- Root cause analysis from production launchd log: traced silent 401 to non-rotating token chain in under 10 minutes

---

## Phase WF12 — launchd + Telegram + MEMORY.md Injection

**Status:** Complete

### Problem

Three automation gaps remained after WF11: (1) `/daily_update` still required a human to run it each day — no scheduled automation; (2) the morning report existed as a file but required manual copy-paste to Telegram; (3) `run_phase.py` spawned Agent SDK sessions without MEMORY.md, meaning autonomous runs lacked all the accumulated feedback rules and behavioral constraints that interactive sessions rely on.

### Architectural Risk

- **launchd env gap.** launchd jobs run in a minimal environment — no venv, no `.env` loaded automatically. Hardcoding paths or using system Python would silently fail. Solved by resolving `sys.executable` at install time and writing it into the plist.
- **MEMORY.md path encoding.** The Claude projects directory encodes the repo path with `/` → `-`. Any off-by-one on the leading `-` would silently skip memory loading. Verified with a path existence check before committing.
- **Telegram credentials in git.** Bot token and chat ID must never be committed. Documented in `.env.template`; actual values stay in `.env` (gitignored).

### Design Decision

- **Template + install script pattern.** Plist templates with `__VENV_PYTHON__` and `__REPO_ROOT__` placeholders are committed; `install_launchd.py` resolves them at install time using `sys.executable` and the script's parent path. Machine-specific paths never reach git.
- **Dynamic MEMORY.md path.** Path derived at runtime: `str(REPO).replace("/", "-")` → `~/.claude/projects/<encoded>/memory/MEMORY.md`. Fail-open: if not found, logs a warning and continues without memory rather than aborting the phase run.
- **`send_morning_report.py` reads today's artifact.** Decoupled from generation — the launchd schedule (06:15 PST) assumes `/daily_analysis` already ran and wrote `artifacts/morning_reports/YYYY-MM-DD.txt`. Exits non-zero with descriptive message if file is missing.

### Outcome

- Two launchd jobs installed via `python scripts/install_launchd.py`: daily pipeline at 17:30 PST, morning report delivery at 06:15 PST
- `run_phase.py` now logs `[memory] Loaded N chars` on every autonomous run — MEMORY.md content visible in phase logs
- Telegram delivery with 4000-char truncation guard prevents API errors on long reports
- 251 tests passing; no changes to core pipeline logic

### Skills Demonstrated

- launchd job design: template + runtime resolution pattern; environment variable injection; log path configuration
- Secure credential handling: `.env.template` documentation pattern; no secrets in git
- Autonomous agent observability: MEMORY.md injection closes the context gap between interactive and headless sessions

---

## Phase WF13 — Full Daily Pipeline Automation

**Status:** Complete

### Problem

WF12 automated `run_daily_update.py` at 17:30 and sent a pre-generated morning report at 06:15, but the LLM-written observations from `/daily_analysis` and `/weekly_analysis` (chasing detection, discipline notes, verdict, action items) still required a manual Claude Code session. The daily pipeline was incomplete: fills were imported and trades derived, but no analysis reached the user without human interaction.

### Architectural Risk

- **Agent SDK inside launchd.** The nested session error occurs when `run_phase.py` is launched from inside a Claude Code terminal. launchd spawns a native process, bypassing this restriction — but the pattern needed verification. Reused the exact `ClaudeAgentOptions` + `query()` pattern from `run_phase.py` to eliminate guesswork.
- **Sequential SDK sessions.** Each `/daily_analysis`, `/weekly_analysis`, and `/morning_report` invocation is a separate Agent SDK session with its own system prompt. Build system prompt once per call using the same CLAUDE.md + MEMORY.md injection pattern as `run_phase.py`.
- **Hard stop on step 1.** If `run_daily_update.py` fails (e.g., Schwab API down), the pipeline must abort. Analysis on stale data is worse than no analysis. Implemented as `sys.exit(1)` on non-zero subprocess return code.

### Design Decision

- **Single orchestrator script.** `run_daily_pipeline.py` owns all 6 steps. No intermediate scripts, no chaining shell scripts. One entry point, one log file per run.
- **Graceful on missing Telegram creds.** Steps 5–6 are skipped with a warning rather than failing — allows running the pipeline in dev/test environments without credentials.
- **Weekly analysis sends most-recent file.** Rather than computing the filename, reads `sorted(artifacts/weekly_analysis/*.md)[-1]` — robust to week-in-progress filenames.
- **13:15 PST schedule.** Market closes at 13:00 PST; 13:15 gives 15 minutes for any late fills to settle before import.

### Outcome

- `scripts/run_daily_pipeline.py` created: 6-step fully automated post-market pipeline
- launchd schedule changed from 17:30 to 13:15 PST; plist updated to call `run_daily_pipeline.py`
- Full LLM analysis (chasing detection, discipline notes, verdict, action items) delivered to Telegram daily without human interaction
- 251 tests passing; no changes to core pipeline logic

### Skills Demonstrated

- Claude Agent SDK orchestration: headless multi-step pipeline driving slash commands as SDK prompts
- launchd job management: schedule updates, plist template pattern, `install_launchd.py` reinstall cycle
- Pipeline design: fail-closed on data step, fail-open on delivery step; single log file per run

---

## Phase WF15 — Morning Report Weekend Skip Fix

**Status:** Complete

### Problem

The Monday morning Telegram brief was silently missing. Friday's pipeline computed `tomorrow = today + 1 day`, producing a Saturday filename (`2026-04-12.txt`) that the 06:15 weekday send job never finds on Monday. The bug was invisible until a Monday brief failed to arrive.

### Design Decision

Added a one-line weekday check in `run_daily_pipeline.py`: if `today.weekday() == 4` (Friday), use `+3 days` (Monday); otherwise `+1 day`. No abstraction needed — the rule is a single conditional covering the only edge case that matters for a Mon–Fri trading schedule.

### Outcome

- Monday morning briefs now generated correctly by Friday's pipeline
- Zero regressions; WF-track change only

### Skills Demonstrated

- Root cause analysis from launchd logs: traced missing Monday brief to Saturday filename in under 5 minutes
- Minimal fix: one conditional, no new abstractions, no test changes needed

---

## Phase WF14 — Monthly P&L Table

**Status:** Complete

### Problem

The `/monthly_analysis` command had no historical context — each run showed the current month in isolation, with no way to see where that month ranked against prior months. Users had to manually consult the journal dashboard to compare month-over-month performance.

### Architectural Risk

- **Data source divergence.** A separate computation path for all-time P&L could drift from the dashboard's grouping logic, producing values that disagree with the source of truth.
- **Error propagation.** A failure reading journal data for the historical table could crash the entire analysis run, losing the current-month output entirely.

### Design Decision

- **Same source, same grouping.** The all-time table reads from `trades_derived` in `journal.xlsx` and groups by `open_timestamp` calendar month — identical to the dashboard, so values are always consistent.
- **Fail-open on error.** The computation is wrapped in try/except; on any failure `monthly_pnl` is set to `[]` and the section is omitted from output. The rest of the analysis is unaffected.
- **Current month marker.** The row matching `TARGET_MONTH` gets a `←` suffix — instantly visible where the current month sits in the historical sequence without needing to mentally scan dates.
- **WF-track only.** One file changed: `.claude/commands/monthly_analysis.md`. No domain, adapter, schema, or core OS changes required.

### Outcome

- "All-Time Monthly P&L" section added to `/monthly_analysis` output, saved `.md` artifact, and Telegram delivery
- Historical P&L visible in chronological order with current month marked on every run
- Section omitted gracefully if journal is unavailable — zero crash risk
- All 251 tests passing; no existing behavior changed

### Skills Demonstrated

- Command architecture: extending a multi-step slash command with a new data section while preserving all existing output
- Fail-open design: graceful degradation when optional data source is unavailable
- Data consistency: matching dashboard source and grouping logic exactly to prevent metric disagreement

---

## Phase A6 — Tagging, Rule Compliance & Decision Quality

**Status:** Complete

### Problem

Raw P/L data alone can't answer the most important trading questions: "Where do I
make money?" and "Am I following my system or drifting?" After A5 delivered intraday
bar data, the logical next step was to auto-compute trade classification tags that
expose *why* a trade worked or failed, not just *whether* it did.

The pipeline needed to go from: a list of closed trades (trade_id, direction, P/L)
to: a fully-labeled dataset with setup type, location, market structure, rule compliance,
and execution quality metrics attached to every trade.

### Architectural Risk

**Risk 1 — Silent failure on missing bars.** Bar data may not exist for a given
date/symbol (weekends, data gaps, new symbols). A hard crash in the middle of
`journal_derive_trades.py` would corrupt the workbook.

**Risk 2 — Manual field overwrite.** `execution_quality` and `mistake_tag` are
post-session ratings entered manually by the trader. A clear-and-rewrite pipeline
would erase them on the next run unless explicitly preserved.

**Risk 3 — Setup criteria contradictions.** Criteria 4 and 6 of `setup_quality`
(range potential ≥ 0.5% from VWAP, AND VWAP not extended) are mathematically
near-exclusive: being far enough from VWAP for criterion 4 almost guarantees
"extended" for criterion 6. Maximum achievable score = 6 only at the boundary
(exactly 0.5% = `above_vwap`, not `extended_above`).

### Design Decision

**Fail-open for bar data.** Missing or unreadable bar files return `None`; all
bar-dependent tags default to empty strings; `mae`/`mfe` default to 0.0. The
pipeline never aborts due to missing market data.

**Snapshot-before-clear for manual fields.** `export_trades()` reads all existing
`execution_quality` and `mistake_tag` values from the sheet (by `trade_id`) before
the clear-and-rewrite. After computing auto tags, manual values are merged back in.
Idempotent: running the pipeline twice produces identical output.

**Tag dependency ordering.** Tags computed in dependency order within `compute_tags()`:
`auction_state` (no deps) → `vwap`/`location` (bars) → `market_state` (bars) →
`acceptance_type` (location + bars) → `setup_quality` (all prior) → `decision_quality`
(setup_quality + trade_allowed). No circular dependencies.

**14 auto-computed fields + 2 manual-only.** Extended Trade dataclass with defaults;
backwards compatible with all existing tests and workbooks using the 14-column schema
(the new 28-column schema is additive).

### Outcome

- `domain/trading/journal/tag_engine.py` — 828 LOC implementing 12 auto tags + MAE/MFE
- `domain/trading/journal/models.py` — 14 new fields added to Trade dataclass
- `adapters/broker/tos/trade_export.py` — extended from 14 to 28 columns with preservation
- `scripts/journal_derive_trades.py` — tag_engine wired in after FIFO
- 53 new unit tests; 309 total; all passing
- Production data: all 1,719 trades now have tags computed on next pipeline run

### Lessons Learned

- Boundary conditions matter: documenting why max `setup_quality` = 6 requires exactly
  0.5% from VWAP prevents future confusion about the scoring math.
- Acceptance_type logic: high/low-based "tests level" vs close-based "broke level"
  required careful separation to avoid false "acceptance" results for reversal bars.
- The snapshot-preserve pattern is reusable for any manual annotation that coexists
  with pipeline-computed fields in the same workbook.

### Skills Demonstrated

- Domain modeling: extending a dataclass with 14 optional fields while maintaining
  full backwards compatibility
- Fail-open pipeline design: graceful degradation when external data (bar files) is absent
- Snapshot-and-restore pattern: preserving user-entered data across clear-and-rewrite
- Tag dependency analysis: ordering 12 interdependent computations without circular refs
- Boundary condition documentation: mathematical proof that criteria 4+6 of setup_quality
  are satisfiable simultaneously only at exactly 0.5% distance

---

## Phase WF16 — Session Forensic Analysis

**Status:** Complete

### Problem

Post-session analysis was limited to aggregate P&L and a few behavioral flags.
There was no automated way to answer "what exactly went wrong and when?" on a
bad day, or "what did I execute well?" on a good day. Additionally, backlog
hygiene (keeping `project_status.md` current) relied on human memory between
sessions rather than being enforced at phase start.

### Architectural Risk

- **Bad-day blind spots.** Without a structured forensic report, recurring
  mistake patterns (chasing, OR drawdown concentration, direction bias) are
  visible only in aggregate monthly data — too late to course-correct.
- **Backlog drift.** Discussed backlog items not captured immediately could
  be lost between sessions, leaving `project_status.md` stale.

### Design Decision

**Governance tooling — `phase_start.md` backlog cleanup step.**
Added Step 5 to `/phase_start`: scan `project_status.md` Backlog section for
stale/landed items and check persistent memory for un-captured backlog items.
If any are found, commit a cleanup before scaffold runs. Enforces the
backlog-capture rule at the point of branch creation rather than relying on
end-of-session discipline.

**Session forensic command — `scripts/session_forensic.py` + `/session_forensic`.**
Implemented a two-layer architecture: a standalone Python computation script
(`session_forensic.py`) handles all deterministic analysis — intraday timeline,
hourly breakdown, direction split, worst-5 trades with FIFO footnote annotation,
four rule simulations (stop-at-N, skip-OR-stop-at-N, hard stop -$300/-$500),
and A6 tag summary with per-criterion setup quality breakdown. The slash command
drives the LLM-generated observations layer on top of the computed data, adapting
tone for Red/Green/Flat sessions and referencing tag percentages when A6 data is
populated. Pipeline integration in `run_daily_pipeline.py` reads the daily_analysis
JSON artifact to extract `net_pnl`, conditionally runs forensic when |P&L| ≥ $200,
and appends it to the Telegram payload with a clear divider.

### Outcome

- `scripts/session_forensic.py`: 23 unit tests covering all simulation helpers,
  direction split verdict logic, worst-trade ranking, intraday timeline, and
  fail-open behavior for missing journal or no trades.
- `/session_forensic` slash command delivers Telegram-ready output (≤60 chars/line)
  with LLM observations adapted to session outcome.
- Pipeline auto-triggers forensic delivery on significant days without any manual
  invocation; skips silently on flat days.
- All 332 tests pass; no changes to domain/, adapters/, core_os/, schemas/.

### Lessons Learned

- Separating the computation layer (Python script) from the LLM layer (slash
  command) allows the pipeline to call the script directly for testing and replay
  while the slash command adds the qualitative observations.
- The `--json` flag pattern (used also in daily_analysis) is the right interface
  for Python-to-LLM handoffs: structured data in, narrative observations out.
- Hard stop simulation must include the triggering trade in the result (stops at
  the first trade where cumsum crosses threshold, not the trade before it).

---

## Phase A7 — Analytics & Performance Intelligence

**Status:** Complete

### Problem

After A6 tagged all trades, the question became: which tag combinations actually
produce positive expectancy? Without a historical edge table, WF17 (real-time
alerting) would have no data-driven basis for filtering setups worth acting on.
Edge intuition and gut-feel are not reproducible; a schema-validated, audited
artifact is.

### Architectural Risk

Tag combinations explode combinatorially: 8 tag columns at depth 1–3 can produce
hundreds of entries. Without a cutoff (MIN_SAMPLE_N=20) and confidence interval
check, POSITIVE_EDGE classifications would be noise-driven. The depth-3 list
needed to be curated (4 WF17-relevant triples) rather than all 56 combinations,
to avoid combinatorial explosion and ensure meaningful grouping.

### Design Decision

- Implemented `scripts/compute_edge_table.py` with full A-track compliance:
  kill switch check, audit events (5 events: start → computed → schema_pass →
  saved → complete), input snapshot, and schema gate that blocks writes on failure.
- `edge_signal` uses a 4-level hierarchy: INSUFFICIENT_DATA (n<20), UNCERTAIN
  (CI width > |expectancy|), POSITIVE_EDGE, NEGATIVE_EDGE, NEUTRAL.
- `lookup_edge()` exported as WF17 public interface — searches from depth 3 down
  to depth 1, returning the best available match for a live setup's tag dict.
- Schema enforces all required fields with `additionalProperties: false`.

### Outcome

- 1,685 tagged trades (Mar 5 2026+) produce 600 edge entries across depths 1–3.
- 13 POSITIVE_EDGE, 9 NEGATIVE_EDGE, 321 UNCERTAIN, 257 INSUFFICIENT_DATA.
- `artifacts/edge_table/edge_table.json` passes full jsonschema validation.
- 24 unit + integration tests; all pass. Full suite 357 tests, 0 failures.
- `/edge_analysis` slash command delivers Overview, Top Edge Signals, Risk Signals,
  Time-of-Day P&L, Compliance Trend, Drawdown Trend, and Depth-3 Highlights.

### Lessons Learned

- Converting all numeric outputs to Python native types (not numpy) before JSON
  serialization is essential when using `default=str` — numpy floats hit the
  fallback and serialize as strings, failing schema validation.
- Curating depth-3 triples to a fixed list (rather than all combinations) was the
  right call: it keeps the edge table WF17-focused and avoids thousands of low-n entries.
- The `lookup_edge()` depth-fallback pattern (3 → 2 → 1) is the right WF17
  interface: always returns the most specific match available without failing on
  partial tag sets.

---

## Phase WF17 — Real-Time Setup Alerting

**Status:** Complete

### Problem

The manual workflow was: take a screenshot of a TOS chart, paste it into ChatGPT,
receive a checklist + TRADE / NO-TRADE recommendation, then manually enter the trade.
This required the user to be actively watching charts. Setups that formed while the
platform was closed were missed entirely. The April 15 example: at 7:47 the user
closed the platform, a breakout formed at 7:50, and the opportunity was gone.

### Architectural Risk

A polling daemon that fires on every bar-level price move would generate noise alerts
and desensitize the user. False triggers on marginal new highs, VWAP drift, and rapid
oscillation were the primary risks. Deduplication needed to survive VWAP drift (a
0.15% tolerance bucket) without suppressing genuinely new setups on reset.

The bar fetch gap also threatened tag column completeness: `run_daily_pipeline.py`
never fetched bar data, causing `location_tag`, `setup_tag`, `acceptance_type`,
`market_state`, and `vwap_condition` to default empty on every daily run.

### Design Decision

- `scripts/setup_detector.py` (~700 LOC): polls Schwab API every 60s during market
  hours (6:25–13:05 PST weekdays), detects 4 patterns (VWAP acceptance/rejection,
  range breakout, VWAP reclaim), deduplicates with 10-bar cooldown and $0.25-bucketed
  reference levels, looks up A7 edge data via `lookup_edge()`, and sends formatted
  Telegram push with TRADE / NO-TRADE / UNCERTAIN recommendation.
- Dedup key buckets reference level to nearest $0.25 to survive VWAP drift.
- `--dry-run` flag prints to stdout; kill switch (`config/STOP_TRADING`) aborts
  at startup and each poll cycle. Fail-open Telegram: detection never crashes on
  send errors.
- Bar fetch wired as steps 1.5/1.6 in `run_daily_pipeline.py` (fail-open — Schwab
  outage does not abort the nightly pipeline). Both steps re-populate bar-dependent
  tag columns that were silently empty before this fix.
- launchd template fires the daemon at 6:25 PST; script loops internally until 13:05
  then exits cleanly — no polling interval or KeepAlive needed in the plist.

### Outcome

- Real-time alerts replace the manual TOS screenshot → ChatGPT workflow.
- Setups detected within 60s of formation; Telegram push arrives even when
  charts are not open.
- `run_daily_pipeline.py` now always yields fully-populated tag columns
  (location_tag, setup_tag, acceptance_type, market_state, vwap_condition).
- 34 unit tests across 8 test classes; all pass. Full suite 391 tests, 0 failures.

### Lessons Learned

- Breakout detection must exclude the current bar from `session_high_prior`
  (`bars[:-1]`) — otherwise every bar that closes at a new high triggers.
- Naive PST via `datetime.utcnow() - timedelta(hours=8)` is the correct timezone
  convention for this codebase (mirrors tag_engine); pytz/zoneinfo would break parity.
- Fail-open at every external boundary (bar fetch, Telegram) is essential for a
  daemon that must survive network outages during the trading session.

---

## Phase WF18 — Failed Breakout Detection

**Status:** Complete

### Problem

WF17 deployed real-time range breakout detection: when price closes 0.1% above the
session high or below the session low, a LONG or SHORT alert fires. However, a common
trap pattern — the "failed breakout" — occurs when price breaks out, then quickly
reverses back through the breakout level, trapping momentum traders. The WF17 detector
had no way to identify this reversal.

The `tag_engine` already categorizes historical trades with `acceptance_type = "failed_breakout"`,
so the A7 edge table contains data for this pattern. The detection logic was the missing piece.

### Design Decision

- Added `detect_failed_breakout(bars, recent_alerts, bar_index)` immediately after
  `detect_range_breakout()` in `setup_detector.py`.
- Scans `recent_alerts` for any `range_breakout` key within the last `COOLDOWN_BARS`
  (10) bar indices. For LONG breakouts: if current close drops below the reference level,
  fire SHORT `failed_breakout`. For SHORT breakouts: if current close rises above the
  reference level, fire LONG `failed_breakout`.
- Dedup key `("failed_breakout", direction, level_bucket)` is intentionally distinct
  from `("range_breakout", ...)` so both the original breakout and the trap alert can
  coexist in `recent_alerts` without collision.
- No new reversal threshold required — closing back through the exact breakout level
  (even by 1 cent) is the trap confirmation signal.
- Wired into `detect_setups()` via new `recent_alerts` and `bar_index` parameters;
  `main()` updated to pass both.

### Outcome

- 6 new tests in `TestDetectFailedBreakout`, all passing.
- `format_alert()` now recognizes `"failed_breakout"` with label "Failed Breakout (Trap)".
- `acceptance_type = "failed_breakout"` already in the accepted list for the ✓ checkmark
  row — A7 edge lookup immediately applies to detected trap setups.

### Lessons Learned

- Reusing `recent_alerts` as the trap trigger source is more reliable than re-inspecting
  price bars: the original breakout bar may have scrolled out of the detection window.
- A distinct dedup key per pattern type is essential for multi-stage pattern detection
  where multiple alerts from the same price level must coexist.

---

## Hotfix WF17-HF2 — Setup Detector Caffeinate Fix

**Status:** Complete

### Problem

On second live trading day (April 17, 2026), the daemon polled once at 6:36 AM then
went silent for 70 minutes. `time.sleep(60)` pauses when the Mac enters idle sleep —
the daemon was alive but frozen mid-sleep, missing any setups that formed during the gap.

### Design Decision

Wrapped the Python process with `/usr/bin/caffeinate -i` in the launchd plist
`ProgramArguments`. `caffeinate -i` is a macOS built-in that prevents idle sleep
while the wrapped process is running. The Mac stays awake during market hours
(6:25–13:05 Pacific) automatically, with no code changes to the daemon itself.

### Outcome

- Idle sleep no longer interrupts polling cadence.
- `caffeinate` exits when the daemon exits at 13:05 — Mac resumes normal sleep behavior outside market hours.

### Lessons Learned

- `time.sleep()` is not wall-clock reliable on macOS when idle sleep is enabled.
- `caffeinate -i <process>` is the correct pattern for any macOS daemon that must not be interrupted by idle sleep.

---

## Hotfix WF17-HF1 — Setup Detector Launchd & Timezone Fixes

**Status:** Complete

### Problem

Three issues discovered on first live trading day (April 16, 2026):
1. Log file stayed empty — Python's stdout block-buffering meant no output flushed to the launchd log file during the session.
2. All timestamps were 1 hour behind the Mac clock — hardcoded `UTC-8` offset is PST, but April is PDT (UTC-7). Daemon was showing 7:38 AM when the actual time was 8:38 AM.
3. launchd fired at 7:25 AM PDT instead of 6:25 AM PDT — plist used 14:25 UTC (= 6:25 PST = 7:25 PDT) rather than 13:25 UTC (= 6:25 PDT).

### Design Decision

- Added `PYTHONUNBUFFERED=1` to plist `EnvironmentVariables` — forces line-buffered stdout, logs flush immediately.
- Replaced `datetime.utcnow() - timedelta(hours=8)` with `datetime.now()` throughout `setup_detector.py` — uses Mac system local time, auto-handles PST/PDT transitions with no code change needed.
- Changed plist `Hour` from 14 to 13 (UTC) so launchd fires at 6:25 AM PDT.

### Outcome

- Log flushes immediately; poll heartbeats visible in real time.
- All timestamps match Mac clock exactly.
- Daemon fires at correct time tomorrow.

### Lessons Learned

- launchd `StartCalendarInterval` uses UTC — always verify UTC conversion for the current DST offset, not the standard offset.
- `datetime.now()` (local system time) is simpler and more correct than manual UTC offsets when the deployment machine's timezone is known and stable.

---

## Phase WF19 — Schwab OAuth Token Keepalive & Failure Alerting

**Status:** Complete

### Problem

The Schwab refresh token expires silently if no successful API call occurs within 7 days. Two callers — `schwab_fetch_fills.py` and `setup_detector.py` — were swallowing OAuth errors without alerting. The setup detector daemon would appear to be running while fetching zero bars every poll cycle; the fills script would exit 1 with only a stderr message nobody was watching.

### Design Decision

- **Proactive keepalive script** (`schwab_token_keepalive.py`) wired as step 0 of the daily pipeline. Calls `get_access_token()` each trading day, which forces a token rotation and resets the 7-day expiry window.
- **Fail-open pipeline integration**: keepalive failure sends a Telegram alert and logs a warning, but the pipeline continues — analysis and report steps that don't require Schwab API should still run.
- **`_oauth_alert_sent` module flag** in `setup_detector.py` ensures exactly one Telegram alert fires per daemon lifetime, not one per poll interval. Daemon stays alive to recover if the token is renewed.
- **OAuthError split from generic except** in `fetch_latest_bars()` — generic errors (network timeout, API outage) do not trigger Telegram, preserving signal quality.

### Outcome

- Token rotates every trading day via launchd + run_daily_pipeline.py; 7-day expiry window is continuously reset.
- All three OAuth callers send Telegram alerts on failure with a `Run: python scripts/schwab_auth.py` prompt.
- 8 new tests covering keepalive success/failure, alert-once behavior, generic-error suppression, and missing-creds safety; full suite: 405 passed.

### Lessons Learned

- Module-level imports in scripts enable monkeypatching in tests; lazy local imports inside functions block it.
- Alert deduplication flags (`_oauth_alert_sent`) are the correct pattern for long-running daemons — alert once per failure mode, not once per poll.

---

## Phase WF20 — Journal Backup via rsync

**Status:** Complete

### Problem

After centralizing `data/journal.xlsx` to Mac Mini as the single source of truth, MacBook had no live copy of the journal. A hardware failure or network partition on Mac Mini could result in lost trade data with no local backup.

### Design Decision

- **launchd plist template** (`com.raheem.agentos.journal_backup.plist.template`) on MacBook fires at 1:30 PM PST Mon–Fri — 15 minutes after the Mac Mini daily pipeline completes at 1:15 PM.
- **`rsync -av --delete`** syncs the entire `data/` directory, propagating both additions and deletions.
- **Four placeholder convention** (`__MACMINI_USER__`, `__MACMINI_HOST__`, `__MACMINI_REPO__`, `__REPO_ROOT__`) matches existing launchd template patterns in the repo.
- No caffeinate needed — rsync completes in under 5 seconds for a small journal directory.

### Outcome

- MacBook `data/` stays in sync with Mac Mini's canonical copy automatically each trading day.
- Zero Python code changes — pure infrastructure (WF-track). Full test suite: 405 passed.

### Lessons Learned

- Simple rsync over SSH is the right tool for single-file/directory backups between trusted local machines; no S3 or backup service overhead needed.

---

## Phase A8 — SQLite Bar Migration

**Status:** Complete

### Problem

Bar data lived as flat JSON files under `artifacts/market_data/YYYY-MM-DD/SYMBOL_1min.json`.
Cross-date queries required loading many files individually; there was no way to ask "give me
all TSLA bars for the past 30 days" without manual file enumeration. The upcoming MCP server
(A10) needs a queryable store. A8 creates that foundation.

### Architectural Risk

Replacing the JSON read path in `tag_engine.py` risked breaking tag computation for all
existing trades. Dual-path (SQLite first, JSON fallback) was essential: it lets the DB be
populated incrementally without the pipeline failing when rows are absent.

### Design Decision

- SQLAlchemy ORM with `DeclarativeBase` + Alembic migrations — same interface regardless of
  backend (SQLite now, PostgreSQL later by changing `DATABASE_URL` only).
- `UniqueConstraint("symbol", "timestamp")` + `INSERT OR IGNORE` makes migration fully
  idempotent; safe to re-run after partial failures.
- `tag_engine._load_bars()` split into three functions: `_load_bars()` (dispatcher),
  `_load_bars_from_db()` (SQLite), `_load_bars_from_json()` (JSON fallback) — SRP preserved.
- JSON files kept as backup — migration is additive, not destructive.
- Kill switch check at entry of migration script; audit events for start/complete/schema gate.

### Outcome

- `core_os/db/` module with engine, session factory, and `Bar` ORM model.
- Alembic migration scaffolding with initial `create bars table` revision.
- `scripts/migrate_bars_to_sqlite.py`: idempotent one-time migration with dry-run, audit
  events, input snapshot, and schema-validated summary artifact.
- `scripts/backfill_bars.py` updated to write to SQLite + keep JSON backup on new fetches.
- `tag_engine._load_bars()` reads SQLite first, falls back to JSON transparently.
- 7 new tests; 412 total pass.

### Lessons Learned

- Dual-path (new store + JSON fallback) is the right pattern for any storage migration in a
  pipeline: zero downtime, gradual rollover, no hard cutover risk.
- Alembic `--autogenerate` from a `DeclarativeBase` model is fast and reliable for initial
  schema creation; worth the setup overhead for future-proofing.

---

## Phase A9 — Intraday Fills Daemon

**Status:** Complete

### Problem

Fills were only in the system at end of day, after the daily pipeline ran. During
market hours there was no way to ask "how am I trading today?" — the journal hadn't
been updated yet. The upcoming A10 MCP server needs intraday fill data to answer
real-time session queries.

### Architectural Risk

Writing fills to `journal.xlsx` during the trading session risks file lock contention
(Excel can have the file open) and partial-write corruption. The solution was a
separate `intraday_fills` table in the existing `bars.db` SQLite database — no
journal touch during market hours.

### Design Decision

- New `IntradayFill` ORM model in `core_os/db/models.py` + Alembic migration (second
  migration in the repo). Unique constraint on `external_trade_id` makes upserts
  fully idempotent — safe to restart daemon mid-day or run `--once` for testing.
- Schema gate first: raw Schwab API response validated against
  `schemas/schwab_transactions.json` before any field access. Validation failure
  skips the poll cycle but keeps the daemon running (fail-open for network hiccups,
  fail-closed for data integrity).
- Input snapshot saved to `artifacts/intraday_fills/YYYY-MM-DD/HHMMSS_raw.json`
  before mapping — deterministic replay invariant (A-track requirement).
- Daemon architecture mirrors `setup_detector.py`: single-process polling loop,
  6:25–13:05 Pacific, `caffeinate` via launchd, kill switch at entry and per-cycle.
- `--dry-run` and `--once` flags make local testing feasible without live API calls.

### Outcome

- `scripts/fills_daemon.py`: polling daemon with kill switch, schema gate, input
  snapshot, idempotent upsert, audit events, and `_log()` throughout.
- `core_os/db/models.py`: `IntradayFill` model added alongside `Bar` and `Alert`.
- `alembic/versions/803766211c78_add_intraday_fills_table.py`: Alembic migration.
- `schemas/schwab_transactions.json`: first JSON schema in the repo — establishes
  the validation pattern for future external API integrations.
- `config/launchd/com.raheem.agentos.fills_daemon.plist.template`: launchd plist.
- 14 new tests (kill switch, schema validation, idempotent upsert, snapshot path);
  470 total passing.

### Lessons Learned

- Separating intraday writes (SQLite) from canonical EOD writes (Excel) eliminates
  file-lock risk while keeping the existing daily pipeline untouched.
- Schema validation that fails-open at the poll-cycle level (skip cycle, keep running)
  is the right stance for a long-running daemon — a single bad API response shouldn't
  take the daemon down for the rest of the trading day.
- Establishing `schemas/` as a repo-level directory early creates a clear convention
  for every future external API integration to follow.

---

## Phase WF21 — Claude Session Pre-flight Check for Pipeline

**Status:** Complete

### Problem

`run_daily_pipeline.py` uses the Claude Agent SDK to spawn a `claude` CLI subprocess that
authenticates via the Claude Code interactive session stored in `~/.claude/`. Sessions have a
TTL — when the Mac Mini session expired on 2026-04-22, the pipeline failed mid-run with a
cryptic "Not logged in" SDK error (no Telegram reports sent, no fills imported).

### Design Decision

Add a pre-flight check at the start of `main()`: run `claude --version` via `shutil.which`
(with expanded PATH to cover launchd's minimal environment) before any Agent SDK calls. If
the session is expired, send an immediate Telegram alert and exit 1 — fail fast with visibility
rather than failing silently mid-pipeline. API key auth was considered but rejected (~$10-30/month
extra cost on top of Claude Code subscription); session expiry is infrequent enough that a
Telegram alert prompting manual re-login is sufficient.

### Outcome

- `run_daily_pipeline.py`: pre-flight `claude --version` check using `shutil.which` with
  expanded search PATH (`~/.local/bin`, `/usr/local/bin`, `/opt/homebrew/bin`). Telegram alert
  fires on session expiry; pipeline exits 1 immediately before any Agent SDK calls.
- Telegram alert is fail-open: missing credentials → skip alert, still exit 1.
- WF-track phase: no changes to `domain/`, `adapters/`, `core_os/`, or `schemas/`.
- 412 tests pass.

### Lessons Learned

- launchd runs with a minimal PATH that excludes user-installed binaries (e.g. `~/.local/bin/claude`).
  `shutil.which` with an explicit search path is required for any binary not in `/usr/bin`.
- Fail-fast with Telegram visibility is cheaper and more reliable than eliminating the session
  dependency entirely (which would require per-token API billing).

---

## Phase WF22-HF1 — Test Suite Hardening: OAuth Mock Gap Fix

**Status:** Complete

### Problem
7 tests in `test_run_daily_update.py` were failing on Mac Mini because `SCHWAB_CLIENT_ID` is set in the production environment, causing `run_daily_update` to invoke the real Schwab API during tests. Tests must be deterministic and environment-independent.

### Solution
Added `@patch("scripts.run_daily_update.os.getenv", return_value=None)` to each of the 7 affected tests. This forces `use_schwab=False` regardless of environment, keeping tests isolated from live credentials. 434 tests now pass cleanly.

### Key Insight
Tests that rely on environment variables for behavior branching must mock those variables — not just the downstream API calls. A green test suite on one machine that fails on another is not a passing test suite.

---

## Phase WF22 — Alert Journal: Persistent Alert Storage and Replay

**Status:** Complete

### Problem

`setup_detector.py` fires Telegram alerts in real time but retained no memory of what it
alerted. After a session there was no answer to "how many setups fired today?", "what was
the average edge signal?", or "if I had taken every alert, what would my hypothetical P&L
be?" The data needed to answer these questions existed — bar data was already in SQLite and
the setup_detector knew pattern, direction, edge, and price at fire time — but nothing
persisted it.

### Design Decision

- **Alerts table in bars.db.** Added `Alert` ORM model (SQLAlchemy) alongside the existing
  `Bar` model. Captures 18 columns: symbol, fired_at, pattern_type, direction, reference_level,
  current_price, location/acceptance/setup tags, market/auction state, edge_signal, expectancy,
  win_rate, recommendation, and dry_run flag. No `UniqueConstraint` — the same setup can re-fire
  after cooldown resets.
- **Fail-open persistence.** `_persist_alert()` wraps the SQLite write in a try/except; if the
  write fails (disk full, locked), `setup_detector` logs a WARNING to stderr and keeps running.
  The alerting daemon's uptime must not depend on the journal write path.
- **Replay script as a standalone artifact.** `replay_alerts.py` queries alerts and bars for a
  given date, matches each alert to its nearest bar (within 90s), and simulates entry/exit
  P&L (5 bars out, 100 shares). Saves to `artifacts/alert_replay/YYYY-MM-DD.md` and prints to
  stdout. Pipeline sends this as a separate Telegram message.
- **WF-track invariant.** No changes to `domain/`, `adapters/`, `core_os/schemas/`, or
  `core_os/audit/`. The only `core_os/` touch is the new `Alert` ORM model.

### Outcome

- `alerts` table auto-created by `Base.metadata.create_all(engine)` at setup_detector startup.
- `replay_alerts.py`: 6 public functions, standalone CLI, saved artifact at `artifacts/alert_replay/`.
- `run_daily_pipeline.py`: step 2c runs replay; Telegram delivery if alerts exist.
- 22 new tests (5 model round-trip, 3 persistence, 14 replay logic). Full suite passes.
- System Architecture section added to `context/project_status.md` as a living overview.

### Lessons Learned

- **Fail-open for journal writes.** The daemon's core function (alerting) must never be blocked
  by a secondary concern (persistence). A WARNING log on stderr is sufficient — the alert was
  sent regardless.
- **`int(n/total * 100)` truncates, not rounds.** 2/3 = 66%, not 67%. Tests must match the
  actual formula, not the "expected human intuition" value.
- **Bar matching uses nearest-within-90s.** A fired_at of 6:32:45 is closer to bars[3] at 6:33:00
  (15s) than bars[2] at 6:32:00 (45s). Test data must account for which bar is truly nearest.

---

## Phase WF26 — Log Timestamps: Remaining 21 Scripts

**Status:** Complete

### Problem

WF25 added `_log()` timestamps to 4 launchd-managed scripts. The remaining 21 scripts in
`scripts/` still used bare `print()` calls with no timestamps. This left most of the codebase
unable to provide time-correlated output in operator logs or post-run debugging.

### Design Decision

Extended the `_log(msg, error=False)` pattern uniformly to all 21 remaining scripts in a single
inline VS Code session (avoiding claude.ai session-limit risk from run_phase.py). Three scripts
required special treatment: `backlog_reader.py` (machine-parsed stdout kept as bare `print()`),
`session_forensic.py` (JSON and report output kept as bare `print()`), and `schwab_auth.py`
(token value output kept as bare `print()` for human copy-paste).

### Outcome

- 21 scripts updated across Groups 1–4.
- Every log line across the entire `scripts/` directory now carries a `HH:MM:SS` timestamp prefix.
- 456 tests pass; no regressions.

---

## Phase WF25 — Log Timestamps: All Launchd-Managed Scripts

**Status:** Complete

### Problem

WF24 added `_log(msg, error=False)` timestamps to `setup_detector.py`. However, four
other launchd-managed scripts (`run_daily_pipeline.py`, `journal_backup.py`,
`send_morning_report.py`, `run_autonomous_scheduler.py`) still used bare `print()` calls
with no timestamps, making it impossible to correlate events in launchd log files by time.

### Design Decision

Applied the same `_log` pattern from WF24 uniformly to all four remaining launchd-managed
scripts. Each script received a module-level `_log(msg, error=False)` helper using
`datetime.datetime.now().strftime("%H:%M:%S")` with a `[script_name]` prefix. All
informational and warning `print()` calls were replaced; unavoidable early import-error
`print()` calls (before `_log` is defined) and SDK streaming output were kept as-is.

### Outcome

- 4 scripts updated: `run_daily_pipeline.py`, `journal_backup.py`, `send_morning_report.py`, `run_autonomous_scheduler.py`.
- All 456 tests pass; no regressions.
- Consistent `[script_name] HH:MM:SS message` format across all launchd log files.

---

## Phase WF24 — Setup Detector Logging Timestamps

**Status:** Complete

### Problem

All stderr/stdout output in `scripts/setup_detector.py` lacked timestamps. When reviewing
`*.error` log files after a trading session, it was impossible to determine what time an
OAuth token failed, what time bar fetches started erroring, or how many polls occurred
before/after an error.

### Design Decision

Added a module-level `_log(msg, error=False)` helper that prepends `HH:MM:SS` to every
message using `datetime.now().strftime("%H:%M:%S")`. Error lines route to stderr; info
lines route to stdout. All 15 bare `print()` calls were replaced with `_log()` calls,
and the poll log line was simplified to remove the manually-formatted timestamp that
duplicated the one now provided by `_log()`.

### Outcome

- `scripts/setup_detector.py`: `_log()` helper added; 15 `print()` calls replaced.
- `tests/scripts/test_setup_detector.py`: `TestLogTimestamp` class with 3 tests (timestamp format, stderr routing, stdout default).
- 456 total tests pass.

## Phase WF23 — Autonomous Scheduler: Backlog-Driven Headless Phase Execution

**Status:** Complete

### Problem

Mac Mini's `run_phase.py` orchestrator required a human to supply the phase ID and slug
on the command line before each run. The "autonomous" execution plan still had a manual
trigger: open Terminal, type the command, paste the spec. To reach true 10/10 automation,
the orchestrator needed to self-select the next phase from the backlog and open the PR
without any keyboard touch.

### Design Decision

- **Backlog reader as a pure function.** `scripts/backlog_reader.py` parses
  `context/project_status.md` line-by-line using a single regex. A phase is _pending_ when
  its heading has no status suffix — neither `(COMPLETE)` nor `(IN PROGRESS)`. The first
  pending phase (top-to-bottom) is returned as `(phase_id, slug)`. No external dependencies;
  14 unit tests cover edge cases including alphanumeric IDs, mixed separators, and
  ampersand/slash slugification.
- **Kill-switch-first orchestrator.** `scripts/run_autonomous_scheduler.py` checks
  `config/STOP_TRADING` _before_ importing the backlog reader or touching the filesystem.
  Exits 1 with a clear error message (including any reason written to the kill switch file)
  if the switch is active.
- **`--auto-pr` flag on run_phase.py.** After `phase_close` completes, `_auto_gh_pr_create()`
  reads `artifacts/pr_prepare/pr_draft.md` and `pr_title.txt`, then runs `gh pr create`
  in-process. Failures are logged but do not abort — the draft remains for manual fallback.
- **launchd plist template.** `config/launchd/com.raheem.agentos.autonomous_scheduler.plist.template`
  fires `run_autonomous_scheduler.py` weekdays at 08:00 local time with `PYTHONUNBUFFERED=1`.
  Placeholders (`__VENV_PYTHON__`, `__REPO_ROOT__`, `__HOME__`) follow the existing pattern
  used by all other launchd templates in this project.

### Outcome

- `scripts/backlog_reader.py`: `get_next_pending_phase()` pure function + CLI with `--json` output.
- `scripts/run_autonomous_scheduler.py`: kill-switch → backlog → `run_phase.py --auto-pr` pipeline.
- `scripts/run_phase.py`: `--auto-pr` flag, `_auto_gh_pr_create()` helper.
- `config/launchd/com.raheem.agentos.autonomous_scheduler.plist.template`: weekday 08:00 schedule.
- 19 new tests (5 slugify, 9 backlog reader, 3 kill switch, 2 dry-run). 453 total pass.

### Lessons Learned

- **Kill switch check before all imports.** By checking `config/STOP_TRADING` before importing
  `backlog_reader`, the scheduler fails fast without touching any other module — even if there's
  an import error in a dependency.
- **Fail-open for auto-PR.** PR creation can fail if `gh` is not authenticated or the title file
  is missing. Logging the error and leaving the draft for manual use is safer than aborting the
  entire phase run.
- **Regex-only parsing is sufficient.** The project_status.md heading format is machine-written
  (by Claude) and highly consistent. A single `re.compile` handles all valid headings with
  optional status suffixes — no markdown parser needed.

---

## Phase A10 — MCP Server for Journal Workbook

**Status:** Complete

### Problem

After A9 delivered real-time intraday fills, there was no way for Claude to query
that data (or trades, bars, or edge statistics) during a conversation. Every query
required a separate script run or manual SQL command. The goal: let Claude answer
"how am I trading today?" and "what's my edge on VWAP longs?" directly in chat,
with zero extra steps.

### Architectural Risk

- **MCP complexity.** The Model Context Protocol is a new protocol; wrong stdio
  framing or async event loop management would silently break tool delivery without
  a clear error.
- **Timezone bugs.** All stored data is UTC; returning UTC to Claude would force it
  to reason about offsets constantly, creating a source of subtle query errors.
- **Kill switch bypass.** An MCP server that ignores the kill switch would let Claude
  query data — or expose the server running at all — when trading is stopped.
- **Audit gap.** Without audit events, tool calls would be invisible to the governed
  pipeline's audit trail.

### Design Decision

- **stdio transport, no HTTP.** `mcp.server.stdio.stdio_server` — Claude Code launches
  the process directly, no ports, no Docker, no daemon management. Simplest possible
  operational model for a single-machine setup.
- **Pacific-only output.** All timestamps converted to `America/Los_Angeles` before
  returning to Claude. Claude never sees UTC offsets.
- **Kill switch at every tool call.** `is_kill_switch_active()` checked in `call_tool()`
  before any data access. Returns a clear error string rather than raising — graceful
  failure that Claude can report.
- **Audit event per tool call.** `AuditLogger` emits `mcp_tool_call` with tool name,
  args, and rows returned — consistent with the audit trail standard established in A9.
- **Read-only by design.** No write paths anywhere in the server. Data sources:
  `bars.db` (SQLAlchemy), `journal.xlsx` (pandas read_excel), `edge_table.json` (json.load).

### Outcome

- `scripts/journal_mcp_server.py`: 6 tools — `get_intraday_fills`, `get_trades`,
  `get_today_summary`, `get_edge`, `get_bars`, `get_performance_summary`.
- `config/mcp_settings_template.json`: plug-and-play Claude Code config template.
- 16 tests covering all 6 tools + kill switch blocking + edge table filtering.
- 486 total tests passing.

### Lessons Learned

- **MCP over stdio is simpler than it looks.** The `mcp` package handles all framing;
  the server is just Python async functions. The operational model (one process per
  Claude Code session) is a good fit for a single-machine setup.
- **Pacific-only output is the right call.** Any UTC leakage forces Claude to reason
  about timezone offsets, which is exactly the kind of cognitive overhead that MCP is
  supposed to eliminate.
- **Kill switch + audit at the MCP layer closes the loop.** Every automated path in
  this system — daemon, pipeline, MCP server — now checks the kill switch and emits
  an audit event. The governance model is consistent end-to-end.

---

## Phase WF27 — Intraday P&L: MCP Tool + Telegram /status

**Status:** Complete

### Problem

After A10 delivered MCP tools for Claude queries, the only way to check intraday
status was to SSH into Mini and query Claude. Checking from a phone required a
separate channel. The FIFO engine that computes trade P&L ran only at end of day
via `journal_derive_trades.py` — there was no live P&L during the session.

### Design Decision

- **FIFO logic lives once.** `_compute_intraday_pnl()` defined in
  `journal_mcp_server.py` and imported by `telegram_bot.py`. One implementation,
  two delivery channels — Claude via MCP, and the user via Telegram.
- **Long-polling, not webhook.** Mac Mini is behind NAT. Telegram long-polling
  (30-second timeout) requires no inbound ports. Bot sleeps for free while waiting
  for commands.
- **CHAT_ID filtering.** Bot silently ignores all senders except the configured
  `TELEGRAM_CHAT_ID`. No reply given to strangers — prevents information leakage
  if the bot token is ever exposed.
- **Kill switch at command handler.** `/status` checks `is_kill_switch_active()`
  before touching the DB, consistent with all other automated paths.
- **launchd KeepAlive.** Bot runs 24/7 on Mini alongside fills_daemon and
  setup_detector. Restarts automatically on crash.

### Outcome

- `scripts/journal_mcp_server.py`: 7th tool `get_intraday_pnl` added.
- `scripts/telegram_bot.py`: long-polling bot with `/status`, `/kills`, `/help`.
- `config/com.raheem.agentos.telegram_bot.plist.template`: launchd wiring.
- 17 new tests (6 for `TestGetIntradayPnl`, 11 for `TestFormatStatus` +
  `TestHandleCommand`). 512 total tests passing.

### Lessons Learned

- **Same logic, two channels.** Sharing `_compute_intraday_pnl()` between MCP
  and Telegram means a single bug fix reaches both callers. Avoided the temptation
  to duplicate the FIFO logic into the bot script.
- **Long-polling is the right choice for a single-user bot behind NAT.** Webhook
  would require an inbound port and TLS cert — significant operational overhead
  for a personal-use bot. The 30-second hold adds no meaningful latency for
  intraday queries.

---

## Template — Future Phases

## Phase A11 — Journal SQLite Migration

**Status:** Complete

### Problem

`journal.xlsx` had become a bottleneck: openpyxl full-file reads for every query,
no concurrent access across machines, and fills data siloed from the `bars.db`
infrastructure that already held bars, alerts, and intraday fills. The MCP server
(A10) proved the access patterns — canonical fills and trades were consistently the
slowest part of any Claude query. The goal: migrate both tables to SQLite, enable
SQL joins with intraday fills and alerts, and expose all-time dashboard metrics via
a new `get_summary` MCP tool.

### Architectural Risk

- **Manual field destruction.** `execution_quality` and `mistake_tag` are manually
  entered in the xlsx sheet. A naive clear-and-rewrite would destroy them on every
  re-derivation, which is unacceptable for a coaching-focused system.
- **Migration integrity.** One-time migration from xlsx to SQLite must be idempotent
  (safe to re-run) and must preserve every row including manual annotation fields.
- **Dual-write gap window.** During the transition, fills written to xlsx but not
  yet migrated would be invisible to SQLite readers. The xlsx must remain the
  fallback until the migration completes on Mac Mini.
- **Test regressions.** The existing MCP server test suite mocked `pd.read_excel`
  for trade queries. Switching `_get_trades` to SQLite would break those mocks
  silently if not updated.

### Design Decision

- **Manual field snapshot-delete-insert-restore.** `export_trades_to_db()` snapshots
  `{trade_id: (execution_quality, mistake_tag)}` before deleting, then restores after
  insert. `trade_id` is a SHA-256 of fill IDs — same fills always produce the same
  ID — so the restore is safe even when derived values change.
- **fill_id dedup via UNIQUE constraint + IntegrityError skip.** The dedup key is the
  existing SHA-256 content hash from `import_to_excel.py`. Inserting a duplicate silently
  skips — no retry, no partial write.
- **SQLite-first with xlsx fallback.** `compute_edge_table.py`, `session_forensic.py`,
  and `backfill_analysis.py` all try SQLite first and fall back to xlsx with a warning.
  This gives gradual migration with no hard cutover.
- **`_compute_summary()` extracted from `write_dashboard()`.** The computation logic
  is now shared: xlsx writer calls it, `get_summary` MCP tool calls it. No duplication.
  Same numbers guaranteed by construction.
- **Dual-write in pipeline.** `run_daily_update.py` writes to both xlsx and SQLite
  after every derive run. No data is lost if a rollback is needed.

### Outcome

- `core_os/db/models.py`: FillRecord + TradeRecord ORM models with UNIQUE constraints
- `alembic/versions/c3f1a2b4d5e6_add_fills_and_trades_tables.py`: migration
- `scripts/migrate_journal_to_sqlite.py`: idempotent one-time migration script
- `adapters/broker/tos/import_to_excel.py`: `write_fills_to_db()` dual-write
- `adapters/broker/tos/trade_export.py`: `export_trades_to_db()`, `_compute_summary()`
- `adapters/broker/tos/fill_reader.py`: `read_fills_from_db(date, stock_only)`
- `scripts/journal_mcp_server.py`: 3 new tools — `get_fills`, `get_summary`, and
  `get_trades` switched to SQLite (9 total tools now)
- 546 tests passing, 0 failures. New test files: test_models_a11.py,
  test_migrate_journal.py, test_trade_export_sqlite.py; updated: test_journal_mcp_server.py

### Lessons Learned

- **Test infrastructure must evolve with the data layer.** Switching `_get_trades`
  from `pd.read_excel` to SQLite required updating the entire mock strategy in the
  test suite. Planning for data layer changes should include a test migration plan.
- **Snapshot-restore is the right manual field preservation pattern.** It's
  deterministic (same fill IDs → same trade ID → same snapshot key), safe under
  re-derivation, and doesn't require any user-visible workflow change.
- **SQLite-first with fallback is a better migration strategy than a hard cutover.**
  It lets the system validate SQLite data quality in production before removing the
  xlsx dependency, with zero risk of data loss.

---

## Phase WF29 — Journal Integrity Check

**Status:** Complete

### Problem

During the A11 dual-write transition period, fills and trades are written to both
`journal.xlsx` and SQLite (`bars.db`) on every pipeline run. There was no automated
verification that the two stores stayed in sync. A silent divergence — a write that
succeeded to xlsx but failed to SQLite, or vice versa — would cause `get_summary`
(MCP, reads SQLite) to disagree with the dashboard (reads xlsx) with no visible indication.

### Architectural Risk

- **Silent divergence.** If dual-write fails half-way (e.g. SQLite locked, openpyxl
  exception), one store advances and the other does not. Next day's pipeline run could
  compound the gap. The user would see different numbers in Claude vs the dashboard
  with no clue why.
- **Manual field drift.** `execution_quality` and `mistake_tag` are preserved by the
  snapshot-restore pattern in `export_trades_to_db()`. Any regression in that logic
  would silently erase trader annotations.
- **Pipeline error blindness.** `run_daily_pipeline.py` logs to a file on Mac Mini.
  A failing step (e.g. bar fetch 500, fills_daemon crash) produces no Telegram alert
  by default — only a non-zero exit that nobody sees until the next morning.
- **P&L discrepancy.** `get_summary` MCP tool computes P&L from SQLite TradeRecords.
  The xlsx dashboard computes from `trades_derived`. A precision or rounding difference
  between the two code paths would produce a dollar-level disagreement that looks like
  a pipeline bug.

### Design Decision

- **Five-check verification script** (`scripts/journal_integrity_check.py`) runs 5
  checks in sequence: (1) fill count SQLite vs xlsx, (2) trade count SQLite vs xlsx,
  (3) pipeline error scan (grep launchd log for ERROR/CRITICAL/Traceback), (4) manual
  field preservation (execution_quality/mistake_tag rows in SQLite match xlsx),
  (5) P&L delta between `get_summary` computation and xlsx dashboard cell.
- **launchd plist template** fires at 1:45 PM PST Mon–Fri on Mac Mini — 15 minutes
  after journal_backup rsyncs the journal to MacBook, ensuring the check sees the
  final post-pipeline state.
- **Telegram delivery** uses the existing `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID`
  env vars. Report format: plain text with pass/fail per check and a PASS/FAIL
  summary header for at-a-glance status. Fail-open on Telegram: missing creds
  log a warning but never abort the check.
- **WF-track only.** No changes to domain/, adapters/, core_os/, or schemas/.
  Pure observability layer on top of the existing dual-write pipeline.

### Outcome

- `scripts/journal_integrity_check.py`: 5 checks, fail-open Telegram delivery,
  `_log()` timestamps throughout, `--dry-run` flag for local testing.
- `config/launchd/com.raheem.agentos.journal_integrity_check.plist.template`:
  1:45 PM PST Mon–Fri schedule; placeholder convention matches existing templates.
- Daily Telegram report confirms dual-write health without manual inspection.
- WF-track; no test additions required (observability script, no domain logic).

### Lessons Learned

- During any dual-write transition, a daily reconciliation check is cheaper to build
  than debugging a silent divergence discovered weeks later.
- P&L delta check must account for floating-point representation: a threshold of
  $0.01 was chosen to absorb Decimal→float→string round-trips without masking
  real discrepancies.
- Scanning the internal pipeline log for `WARNING: export_trades_to_db failed` is a useful complement to pipeline
  exit codes — some fail-open steps swallow exceptions that would otherwise be invisible.

---

### Phase WF30 — Alert Outcome Feedback Loop

**Status:** Complete

### Problem

`setup_detector` fired 90 alerts all returning `UNCERTAIN` because the A7 edge engine
read from `TradeRecord` (manual trades) which lacked sufficient samples per tag combination.
Meanwhile, `replay_alerts.py` computed WIN/LOSS/FLAT outcomes but discarded them to
markdown only — the edge engine never learned from historical alert performance.
This blocked A12 automated trading, which filters on `recommendation='TRADE'`.

### Architectural Risk

Without closing the feedback loop, the system would never accumulate enough signal to
move from UNCERTAIN to TRADE for any pattern. A12 would remain permanently gated.
The fix required adding mutable outcome columns to an existing production table without
breaking the 90 existing rows.

### Design Decision

Four nullable columns added to `Alert` model + Alembic migration (idempotent, existing rows
unaffected). `replay_alerts.py` persists outcomes after computing; a `--backfill` flag
loops all historical dates. A new `compute_pattern_edge()` function groups alerts by
`pattern_type + direction` (MIN_PATTERN_SAMPLE=15), applies the same edge signal
thresholds as the tag-based table, and saves `pattern_edge.json`. `setup_detector`
loads the pattern edge at startup (fail-open) and checks it before falling through
to tag-based lookup, giving pattern-level historical signal priority.

### Outcome

- 4 new Alert columns + Alembic migration
- `persist_outcomes()` + `--backfill` in replay_alerts.py
- `compute_pattern_edge()` in compute_edge_table.py
- setup_detector: pattern edge → tag edge → UNCERTAIN priority chain
- 21 new tests; 573 total passing
- Post-merge backfill on Mac Mini will populate pattern_edge.json from 90 historical alerts

### Lessons Learned

- Discarding computed results to markdown-only was the root cause of the UNCERTAIN lock-in.
  Any intermediate computation that could inform future decisions should be persisted to DB.
- Fail-open loading of pattern_edge.json (missing file = {} not error) ensures the daemon
  continues operating during the window between deployment and first backfill run.

---

---

### Phase WF31 — Level Detection Engine

**Status:** Complete

### Problem

setup_detector fired Telegram alerts at any detectable pattern regardless of whether
the price was at a meaningful level. This produced noise alerts in the middle of ranges
where no trade edge existed. Gate 2 required an algorithmic level detection system to
determine "is price at a key zone right now?" — but no such system existed. Levels were
identified manually by chart reading, which couldn't be automated.

### Architectural Risk

Without structured level data, Gate 2 would have no input — all alerts would default to
UNCERTAIN, making the entire gate chain useless. The risk was designing a level scoring
system that was too complex to maintain or too simplistic to filter noise reliably.
Zone storage (not single prices) was critical: WF32 needs zone_low/zone_high to generate
human-readable trade plans matching the format used manually.

### Design Decision

Levels stored as zones (zone_low, zone_high, price_centroid) using ±0.15% band for
multi-touch clusters and ±0.10% for single-touch absolutes. PDH/PDL/PDC always included
as guaranteed output slots regardless of score rank. Swing detection uses N=5 bar
confirmation on each side. Chop zone detection flags is_tradeable=False for adjacent
high-touch levels within 2× ATR; PDH/PDL/PDC structurally exempt. Gate 2 queries the
levels table with significance_score >= 2 as the threshold. EOD levels persisted under
next trading date so Gate 2 finds them via date.today() during market hours. When PDC
falls in the same zone as PDL/PDH (close at session extreme), the label is merged
(e.g. "PDL/PDC") to communicate bearish/bullish close context to WF32 without
duplicate Telegram lines.

### Production Validation Findings

During live dry-run validation against real TSLA data, three non-obvious bugs were
discovered and fixed:

1. **DST timezone bug** — bars.db stores timestamps as fixed UTC-8 (not DST-aware).
   The session filter constants assumed EST (UTC-5 offset = 6:30 AM PST = 9:30 AM ET).
   In summer EDT (UTC-4), the actual session open stored as 5:30 AM UTC-8 fell below the
   6:30 AM threshold, silently excluding the first hour of every summer session. Fixed by
   converting stored timestamps to ET (DST-aware via `zoneinfo`) before applying
   market-hour filters.

2. **PDH/PDL/PDC source date** — original code computed PDH/PDL/PDC from the prior
   trading day relative to source_date, but since we persist under next_trading_date,
   the "prior day" for the next session IS source_date itself. Fixed to read PDH/PDL/PDC
   from the session that just closed.

3. **Touch count inflation** — SWING_CONFIRM_BARS=2 generated ~40 swing points per
   prior day; 5 days × 40 points = 200 clustered prices overwhelming current levels.
   Fixed by increasing to n=5 and limiting prior-day touch pool to daily H/L only.

### Outcome

- `compute_levels.py`: EOD + premarket modes; 8 level types (PDH/PDL/PDC/today_high/
  today_low/swing_high/swing_low/vwap/round_number); zone clustering with boundary
  overlap dedup; significance scoring; chop zone detection; market state signals;
  DST-aware session filtering; basic Telegram with PDL/PDC combined label
- `alembic/versions/b2c3d4e5f6a7`: levels + market_state_signals tables
- `core_os/db/models.py`: Level + MarketStateSignal ORM models
- Gate 2 in setup_detector: level proximity + significance >= 2; UNCERTAIN suppressed;
  only TRADE → Telegram; NO-TRADE dropped silently
- 2 launchd plists (EOD 1:05 PM PT + premarket 6:15 AM PT)
- 641 tests passing

### Lessons Learned

- Zone storage (not single prices) was the right call — single prices make proximity
  checks brittle when price is 0.01 away. Zones absorb natural market noise.
- DST bugs are invisible in unit tests using hardcoded datetimes — only caught against
  live bar data where the first hour of every session was silently excluded.
- "Prior day" semantics depend on persist_date vs source_date — when EOD data is
  persisted under next_trading_date, PDH/PDL/PDC must come from source_date, not
  source_date - 1. Easy to get wrong; live validation was the only reliable check.
- Combining PDL/PDC into one label when close = low preserves market context (bearish
  close at lows) for WF32 without redundant output — better than either deduplicating
  or showing two identical lines.

### Phase WF32 — AI Trade Plan Generation

**Status:** Complete

### Problem

After WF31 wrote key price zones and market state signals to bars.db, there was no
automated mechanism to synthesize those signals into an actionable trade plan. The
manual workflow — submitting a chart screenshot to ChatGPT and manually reading the
response — was slow, inconsistent, and not auditable. The system needed to replace
that workflow with a deterministic, schema-validated, fully automated pipeline that
runs twice daily (EOD at 1:10 PM PT and premarket at 6:20 AM PT).

### Architectural Risk

The primary risk was schema non-compliance: if Claude returns prose, markdown-wrapped
JSON, or a plan with "Responsive" as an entry type, the system should block delivery
rather than pass malformed data to Telegram and the DB. A secondary risk was
fail-open behavior on API errors — if any exception caused a partial state (e.g.,
DB write without Telegram or Telegram without DB), the audit trail would be
inconsistent.

### Design Decision

Fail-closed at every failure point: (1) no levels in DB → exit cleanly, no API call;
(2) Claude API exception → log and return, no Telegram; (3) JSON parse failure →
log and return; (4) jsonschema validation failure → log and return. Only on full
success (API call → parse → validate → DB write) is Telegram sent. The schema
(`schemas/trade_plan.json`) uses `additionalProperties: false` and `enum` constraints
on `entry_type` (only "Fade" and "Pullback" allowed — never "Responsive") and
`rank` (PRIMARY/SECONDARY/TERTIARY). Prompt caching (cache_control on the system
prompt) reduces API cost on repeated daily runs. The raw Claude response is stored
in `raw_claude_response` for full audit replay.

### Outcome

- `scripts/generate_trade_plan.py` — 2-mode script (eod/premarket) with kill switch,
  fail-closed API/schema error handling, dry-run mode, `--date` override; system prompt
  embeds explicit JSON field names to prevent Claude from returning differently-named fields
- `schemas/trade_plan.json` — strict schema with enum validation for entry_type,
  rank, direction, setup_type
- `alembic/versions/d4e5f6a7b8c9_add_trade_plans_table.py` — migration adding trade_plans
- `config/launchd/com.raheem.agentos.schwab_fetch_bars.plist` — new automated bar fetch
  job firing at 6:10 AM + 1:00 PM PT, feeds the levels pipeline
- 4 new/renamed launchd plists (WF31 renamed to `com.raheem.agentos.*`, 2 new WF32 plists)
  with pre-filled `/Users/rmac` paths (no placeholder variables)
- `scripts/schwab_fetch_bars.py` — fixed symbol lookup: queries `intraday_fills` (real-time)
  first, falls back to `trades` (EOD), then xlsx; was previously xlsx-only causing failures
  during market hours when today's trades weren't yet derived
- `scripts/journal_backup.py` — fixed: was incorrectly installed on Mini (no-op rsync);
  moved to MacBook; added `--stats` to suppress Telegram when no files actually transferred;
  added `--exclude bars.db` (MacBook has no local MCP server)
- `scripts/run_daily_pipeline.py` — added step 2d: `compute_edge_table.py` runs after
  `replay_alerts.py` each day, keeping `pattern_edge.json` current for setup_detector
- 682 tests passing

### Lessons Learned

- Catching exceptions at the function level (within `run_eod`/`run_premarket`) rather
  than only at the `main()` wrapper is the correct pattern — makes fail-closed tests clean.
- Claude ignores vague "match the schema" instructions — embed the exact JSON field names
  in the system prompt to get consistent output structure.
- `schwab_fetch_bars.py` reading from xlsx for symbol lookup was a pre-A11 artifact;
  always check for DB-first patterns when debugging "no symbols found" failures.
- `journal_backup` running on Mini was a silent no-op sending false-positive Telegrams;
  wrong-machine installations are hard to detect without checking rsync transfer counts.
- `compute_edge_table.py` not being scheduled meant pattern_edge.json was perpetually stale;
  any replay script that produces outcomes needs a downstream recompute in the same pipeline.

### Hotfix A8-HF1 — schwab_fetch_bars Direct Bar Table Write

**Status:** Complete

`compute_levels.py` was failing with "no bars for today" even after `schwab_fetch_bars.py` ran.
Root cause: `schwab_fetch_bars.py` saves bars to JSON artifacts only. `backfill_bars.py` writes
those JSONs to the `Bar` SQLite table — but only for dates that have trades in the journal.
On days with no trades (or before fills are imported), bars stay stranded in JSON indefinitely.

Fixed by adding `_write_bars_to_db()` to `schwab_fetch_bars.py` that writes bars directly to
the `Bar` table after every fetch, whether the JSON was newly fetched or already existed.
Duplicates are skipped via IntegrityError catch (UNIQUE constraint on symbol+timestamp).
Fail-open: DB write failure logs a warning but does not stop the JSON save or exit non-zero.

---

### Hotfix WF34-HF3 — journal_backup launchd Fix

**Status:** Complete

Three compounding root causes prevented `journal_backup` from running reliably via launchd:

1. **XML comment inside `<dict>`** — WF34-HF2 added a `<!-- ... -->` comment between plist
   keys inside the `<dict>` block. `plutil -lint` accepted it as valid XML, but launchd's
   runtime plist parser rejected it silently, setting EX_CONFIG and refusing all runs.

2. **`com.apple.macl` TCC attribute on log files** — Old log files created by the terminal
   had macOS TCC access control that blocked launchd from writing stdout/stderr. Deleting
   the files and letting launchd create fresh ones resolved this permanently.

3. **Fast exit → EX_CONFIG throttle** — Script exits in ~2 seconds when nothing to sync.
   launchd's `minimum runtime` threshold marks rapid-exit jobs as EX_CONFIG and stops
   scheduling them. Fixed with `time.sleep(15)` at the end of the script.

Diagnosis approach: `launchctl asuser $(id -u) python script.py` showed the script works
perfectly in launchd's user context. `xattr` on the log files revealed `com.apple.macl`.
Distinguishing which cause was primary required eliminating each one.

---

### Hotfix WF32-HF1 — Trade Plan API Key Isolation

**Status:** Complete

`run_phase.py` loads `.env` so the Agent SDK can authenticate with Claude. When
`ANTHROPIC_API_KEY` was added to Mini's `.env` for `generate_trade_plan.py`, it was
inadvertently picked up by `run_phase.py`'s Agent SDK calls — switching from
subscription auth (free) to per-token API billing ($3-8 per phase run). The user
incurred $10.15 in unexpected API charges over 3 days.

Fix: rename the env var used by `generate_trade_plan.py` to `TRADE_PLAN_API_KEY`.
Since `run_phase.py` only looks for `ANTHROPIC_API_KEY` (standard SDK convention),
it won't find the renamed key and falls back to Claude Code subscription auth.
Zero code changes to `run_phase.py`.

---

### Hotfix WF34-HF2 — journal_backup ThrottleInterval Fix

**Status:** Complete

`journal_backup` launchd job stopped firing after 3 runs. Root cause: rsync completes in
~2 seconds when nothing to sync; launchd's default throttle kicks in after repeated fast
exits and marks the job EX_CONFIG, then refuses to fire it again. Diagnosed via
`launchctl print` (`runs = 3`, `last exit code = 78: EX_CONFIG`). Fixed with
`ThrottleInterval=0` which disables launchd's throttle for this scheduled job.

---

### Hotfix WF34-HF1 — fills_daemon KeepAlive Restart-on-Crash

**Status:** Complete

Root cause of missing May 19 fills: `fills_daemon` plist had no `KeepAlive`, so a mid-session
crash left it dead until 6:25 AM the next day with no recovery. Fixed with `KeepAlive` +
`SuccessfulExit=false` — launchd restarts on crash but not on clean market-close exit (exit 0).
Also corrected hardcoded `/Users/raheem` paths in the plist template (Mini uses `/Users/rmac`).

---

### Phase WF34 — Plan-Zone Alert Monitor

**Status:** Complete

### Problem / Risk

`setup_detector` fires alerts on algorithmic pattern detection (VWAP crosses,
range breakouts) but frequently returns zero alerts even when price approaches
a planned level. On live trading days with valid WF32 trade plans and multiple
qualifying levels, zero alerts were generated because TSLA's price action didn't
match the algorithmic pattern criteria. Without real-time zone entry alerts, the
human must watch charts manually — eliminating the automation benefit of WF32.

### Design Decision

New additive daemon `plan_monitor.py` that monitors WF32 setup zones directly
rather than detecting algorithmic patterns. The daemon loads today's trade plan
from the `trade_plans` DB table (eod > premarket preference), polls Schwab every
60 seconds for the current TSLA bar close, and fires a Telegram TRADE alert when
price enters any setup zone (±0.3% buffer). One alert per setup per session
(dedup by rank:zone_low key). Separate from `setup_detector` to avoid breaking
existing pattern detection and alert history accumulation.

Two implementation subtleties caught during validation:
1. `_is_market_hours_et()` used `_et_minutes(datetime.now())` which assumes local
   time is PST (UTC-8 fixed). On a PDT machine (UTC-7), this causes the daemon to
   exit 1 hour early, missing the final hour of trading. Fixed with timezone-aware
   `datetime.now(ZoneInfo("America/New_York"))`.
2. `rsync` in `journal_backup.py` was passing `-i id_rsa` without
   `-o IdentitiesOnly=yes`, causing SSH to try all agent keys before the specified
   one — hitting MaxAuthTries and failing daily. Added the flag permanently.

### Outcome

- `scripts/plan_monitor.py` — 371 LOC daemon: kill switch at entry + each cycle,
  DB plan load (eod > premarket), 60s poll loop, timezone-aware market hours check,
  zone proximity detection with 0.3% buffer, emoji-ranked Telegram alerts
  (🎯 PRIMARY / 🔶 SECONDARY / 🔹 TERTIARY), dedup set reset daily, clean exit
  at 1:00 PM PST
- `config/launchd/com.raheem.agentos.plan_monitor.plist` — local-time schedule
  (6:30 AM weekdays, DST-safe), `/Users/rmac` paths, caffeinate to prevent idle sleep
- `tests/scripts/test_plan_monitor.py` — 26 unit tests covering `is_in_zone`,
  `build_alert_key`, `should_alert`, `load_today_plan` (mock DB, eod preference,
  fallback to premarket), `parse_setups`, `format_zone_alert`
- 751 tests passing; WF-track (no domain/schema changes)

### Skills Demonstrated

- Real-time daemon design: poll loop with kill switch re-check, clean exit,
  OS-level process management via launchd
- Timezone correctness: identified and fixed PDT vs PST offset bug before production
- Root cause analysis: traced recurring daily SSH auth failures to missing
  `IdentitiesOnly=yes` in rsync SSH options — upstream fix preventing future regression
- Defensive coding: eod > premarket plan preference, fail-open on missing plan,
  one-alert-per-zone dedup

---

### Phase WF33 — Backtesting Framework

**Status:** Complete

### Problem

WF31 computes price levels and WF32 generates daily trade plans. Before
building WF34 (real-time plan-zone alerts), the plan-zone approach needed
validation against historical data. A rough 2-week manual backtest showed
$3,500 profit at 67% win rate, but no repeatable tool existed to re-run the
analysis when strategy parameters changed (stop size, target, zone proximity).

### Architectural Risk

Without a formal backtest, any parameter change to WF34 (stop size, zone
buffer, min-room filter) would be untested speculation. Backtesting without
pure functions would tangle DB I/O with simulation logic, making tests
impossible without live data.

### Design Decision

Two standalone scripts, each readable independently:
- `backtest_levels.py` — levels table + bars table; purely algorithmic direction
  logic (room_up vs room_down to adjacent levels)
- `backtest_trade_plan.py` — trade_plans table + bars table; uses Claude's own
  setup zones and directions; more accurate but requires plan data

Core simulation helpers (`pick_direction`, `find_zone_touch`, `simulate_trade`,
`compute_stats`) are pure Python functions — no DB calls. Tests run in memory
with synthetic bars. `backtest_trade_plan.py` imports helpers from
`backtest_levels.py` to avoid duplication.

### Outcome

- `scripts/backtest_levels.py` — levels-based backtest CLI; configurable
  shares/target/stop/proximity-pct/min-room; outputs P&L table to
  `artifacts/backtest/levels_YYYYMMDD_HHMMSS.txt`
- `scripts/backtest_trade_plan.py` — plan-based backtest CLI; PRIMARY →
  SECONDARY → TERTIARY priority; min-room filter on |target_1 - entry|
- `tests/scripts/test_backtest_levels.py` — 30 unit tests covering all core
  helpers (pick_direction, find_zone_touch, simulate_trade, compute_stats,
  run_backtest_day, format_report)
- 712 tests passing (30 new)

### Production Validation Findings

Two bugs caught during live dry-run:

1. **Extended hours bars included** — `load_bars()` returned all bars for the date
   including premarket/after-hours. Zone touches during extended hours registered
   as entries, causing NO_TRADE days in the rough estimate to show trades. Fixed:
   filter to regular session (9:30 AM–4:00 PM ET) using the same DST-aware
   `_et_minutes()` logic as compute_levels.py.

2. **999-sentinel direction bias** — `pick_direction()` defaulted to `room=999.0`
   when no adjacent level existed in one direction. Since 999 always beat any real
   room value, it consistently picked the "infinite room" direction regardless of
   actual intraday range. Fixed: when no adjacent level exists, cap room by actual
   session bar range (day_high - zone_high or zone_low - day_low) instead of 999.

After fixes: rough estimate was overoptimistic (~$3,500, 67% win rate). Corrected
result: ~$1,000, 33% win rate over 8 days / 6 trades. Still positive EV at 4:1
R/R, but 6 trades is not statistically significant. Forward testing at 1 share
is the only meaningful validation.

### Lessons Learned

- Separating pure simulation logic from DB I/O (even in scripts) pays dividends
  immediately: 30 clean tests without mocking any DB layer.
- Extended hours bars in bars.db are stored under the same date as the regular
  session — always filter by ET session time before any simulation, not just by date.
- Sentinel defaults (999.0) in comparison logic cause silent bugs — when "no data"
  and "infinite room" are represented by the same value, the wrong direction gets
  picked on every isolated level. Use actual bar range as the fallback instead.
