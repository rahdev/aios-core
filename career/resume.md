# Technical Resume

## Senior Technical Architect / Systems Engineer

---

## Summary

Architect and sole engineer of Core Agent OS — a deterministic, safety-first automation framework for financial data pipelines. Designed and delivered phase-gated architecture from zero, with strict invariants: no silent data corruption, no implicit type coercion, fail-closed defaults, and full auditability. All work test-backed and CI-enforced.

---

## Core Agent OS — Architect & Engineer

**Stack:** Python 3.10+ | pandas | openpyxl | pytest | GitHub Actions CI

### Phase A1 — Raw Journal Ingestion

Designed and built deterministic ingestion pipeline for ThinkOrSwim (TOS) broker CSV exports into a governed Excel journal system.

**Deliverables:**

- **Deterministic CSV parser** with strict schema validation. All columns loaded as strings — zero implicit type coercion. Custom `SchemaMismatchError` on any column mismatch.
- **SHA-256 content-based deduplication.** Deterministic `fill_id` computed from pipe-delimited concatenation of all raw column values. Enables idempotent imports across multiple CSV exports.
- **Idempotent Excel automation** using openpyxl. Two-mode operation (rebuild / in-place). Dashboard formula preservation with before/after snapshot verification. Atomic row appends with `(added, skipped)` return counts.
- **Canonical domain model.** Broker-agnostic `Fill` dataclass with `Decimal` precision for financial values, timezone-aware `datetime`, and clear required/optional field separation.
- **CI pipeline.** GitHub Actions running pytest on all protected branches (integration, develop, main). PR-only merge policy enforced.
- **Integration test suite.** 8 test cases covering schema validation, idempotency, deep-copy semantics, and error handling.

### Phase A2 — Canonical Fill Mapping

Deterministic mapping of raw broker columns into canonical Fill domain fields with explicit type coercion and fail-closed error handling.

**Deliverables:**

- **Timezone-aware normalization.** TOS timestamps parsed from `M/D/YY HH:MM:SS` format, localized to source timezone (America/Los_Angeles) via `ZoneInfo`, converted to UTC. DST-aware. Display timezone conversion for spreadsheet compatibility (naive datetime output).
- **Fail-closed parsing.** `parse_decimal()`, `parse_quantity()`, and `parse_tos_timestamp()` all raise `MappingError` with field-context on any invalid input. No default values, no silent coercion. Empty strings, NaN, and whitespace all explicitly handled.
- **Row-atomic canonical population.** Columns A–K populated only when ALL canonical cells are empty. All-or-nothing write guarantee. No partial overwrites.
- **Decimal precision throughout.** Financial values stored as `Decimal`, not `float`. Precision preserved from raw CSV string through domain model to Excel output.
- **Deterministic replay infrastructure.** Input/output artifacts persisted with SHA-256-keyed filenames. Replay script verifies same input produces same decision.
- **Comprehensive test coverage.** 29+ test cases across timestamp parsing (including DST), decimal parsing, quantity sign handling, full row mapping, error conditions, and determinism verification.

### Phase WF2 — PR Preparation Automation

Designed and built a deterministic PR validation pipeline enforcing governance rules before any code review.

**Deliverables:**

- **7-step validation pipeline** (`scripts/pr_prepare.py`): diff scope check, WF restricted-path enforcement, pytest execution, PR template heading verification, proposed status patch generation, and structured artifact output. Exit non-zero on any failure.
- **Rule-based AC checkbox patching**: keyword-match rule table maps acceptance criteria text to validator flags. Only objectively verifiable ACs auto-checked; subjective criteria require manual sign-off. Idempotent.
- **Convention-based PR title generation**: deterministic `{prefix}: {PHASE_ID} – {Title}` format derived from `project_status.md`.
- **Structured artifact output**: `pr_title.txt`, `validation_report.md`, `proposed_status_patch.diff` written to `artifacts/pr_prepare/` for downstream use.
- **`/pr` slash command**: reads validation report and full diff to generate a PR body grounded in actual code changes. Includes post-create reminder to request Copilot review on GitHub before merging. Wired to Claude Code settings for discoverability.
- **Test suite**: 144 lines covering diff collection, phase parsing, WF restriction guard, AC rule matching, status patch generation, and full CLI integration.

### Phase WF4 — Daily Ops Automation

Single-command daily journal update pipeline, plus a critical fill_id hash
stability fix discovered in production.

**Deliverables:**

- **Single-command pipeline.** `update_journal_from_export.py` chains extract →
  backup → import → derive → raw-file delete. Eliminated multi-step manual
  process and the silent `--account` omission failure mode.
- **Safe defaults.** `--account` defaults to `TOS_PRIMARY`; canonical columns
  now always populated on import.
- **Sort-stable fill_id hash.** Fixed production bug where positional-index
  fallback caused all stored fill_ids to rotate on every TOS re-export
  (newest-first ordering shifts all row indices). Solution: sort DataFrame by
  content columns before hashing; `row.name` in sort-stable order as
  tiebreaker. Idempotency verified: re-run same CSV → 0 added, 3,740 skipped.
- **Raw export cleanup.** Sensitive broker data deleted automatically after
  successful import. Fail-open: delete failure logs warning, exits 0.
- **Test coverage.** 11 new cases across `test_run_daily_update.py`,
  `test_extract_trade_history.py`, `test_update_journal_from_export.py`;
  full suite 199 tests passing.

### Phase A3.2 — Fill-ID Stability Fix

Identified and fixed a production fill_id hash instability that silently doubled all P/L figures on every Monday re-export.

**Root Cause:** `compute_fill_id` used `row.name` (positional sort index) as a tiebreaker. New historical fills inserted mid-sort shifted all subsequent indices → 4,065 of 4,113 fills received new fill_ids → full re-import → 2x P/L on every journal metric.

**Deliverables:**

- **Occurrence-counter tiebreaker.** Replaced positional `row.name` with a content-keyed occurrence counter (`Counter` over pipe-joined field values). Each fill's id depends on its content and how many identical-content fills preceded it in sorted order — stable across re-exports regardless of insertion position.
- **Hash-stable deduplication verified.** Re-importing the same YTD CSV twice: added=0, skipped=4,248. Idempotency holds even when new historical fills are added.
- **Data recovery.** Journal cleared and reimported from full YTD CSV (4,248 fills → 1,793 trades → correct dashboard). Jan -$1,504.52, Feb -$171.74, Mar -$716.54 — matches pre-bug backup exactly.
- **Three test cases updated.** `test_same_content_different_occurrence_differ` asserts occurrence=0 ≠ occurrence=1; occurrence exclusion tests de-coupled from `row.name` artifact.
- **215 tests passing.** No regressions.

### Phase A3.1 — Import Pipeline Architectural Cleanup

Removed a production footgun where omitting `--account` silently produced fills invisible to the derive step. Canonical columns A–K are now always populated; `account` is a single data field, not a gate on mapping.

**Deliverables:**

- **Removed `if account is not None:` guard** from `import_fills`. `map_tos_row_to_fill` and `_write_canonical_fill` now always execute for every new fill row.
- **`account=None` leaves column I empty** — all other canonical columns still populated. No behavioral change for callers that provide an account.
- **Test updated.** `test_canonical_empty_without_account` → `test_canonical_populated_without_account`. Assertion flipped: canonical columns must be populated even without account; only column I is None.
- **`/implement_plan` command hardened.** Added commit step: restore `settings.json`, verify only planned files are staged, stage by filename (never `git add .`), commit with conventional message. Prevents settings.json contamination and enforces scope at commit time.
- **Custom Claude Code slash commands** — `/implement_plan` updated with commit enforcement step.

### Phase A4 — Dashboard Activation

Python-driven dashboard population from derived trades, eliminating fragile Excel formulas and ensuring metrics auto-update on every pipeline run.

**Deliverables:**

- **`write_dashboard(trades, wb)`** added to `adapters/broker/tos/trade_export.py` (adapter layer). Metrics: Total Trades, Net P/L, Win Rate, Latest Day P/L, Avg Daily Gain, Avg Daily Loss (excl. top 5 worst days), Monthly P/L, Yearly P/L, All-Time P/L, Biggest Loss Days (top 5), Biggest Gain Days (top 5), Monthly P/L excl. top 5 loss days, Monthly P/L with top 5 loss days capped at -$250, and First 5 Min vs Rest of Day analysis.
- **First 5 min analysis.** Trades opened 06:30–06:34 vs rest of day — count, total P/L, win rate, avg P/L/trade. Evidence-based decision support for whether to trade the market open.
- **Biggest loss/gain days + adjusted monthly views.** Top 5 outlier sessions in each direction; monthly P/L recomputed both excluding the 5 worst days and with those days capped at -$250 — reveals underlying edge masked by blow-up sessions and quantifies the value of a daily hard stop.
- **Avg daily gain / avg daily loss (excl. outliers).** Separates typical session performance from catastrophic outlier days to surface what normal trading looks like.
- **Idempotent clear-and-rewrite.** Same pattern as `export_trades()` — title row preserved, all data rows cleared and rewritten on each run. Verified via test.
- **No Excel formulas.** Values written directly by Python using `_q2()` precision rounding. Eliminates formula fragility under sheet-structure changes.
- **16 new test cases** covering fail-closed behavior, all metric sections, first-5-min split, capped monthly view, idempotency, title-row preservation, and no-mutation-of-other-sheets invariant. 215 total tests passing.
- **Wired into pipeline.** `journal_derive_trades.py` calls `write_dashboard()` as step 6 after `export_trades()`. Dashboard updates automatically on every derive run.
- **Five governance gaps discovered and fixed across two commands.** A4 was the first end-to-end test of the full governance workflow. `/phase_close` hardened with: clean-tree gate, project_status.md commit after AC checkbox application, branch push before PR creation. `/promote` hardened with: pull + pytest on integration before promotion PR, feature branch cleanup (local + remote, fail-open), and human reminder to pull develop and run pytest after merge.
- **Custom Claude Code slash commands** — `/phase_close` and `/promote` both updated with enforcement steps.

### Phase A4.1 — Governance & Dashboard Cleanup

Systematic cleanup of four process and dashboard gaps identified after Phase A4 shipped.

**Deliverables:**

- **Branch policy corrected across 6 locations.** Feature branches now created from `develop` (stable staging) not `integration` (may contain unstable in-flight work). Updated: `CLAUDE.md`, `.claude/commands/phase_start.md`, `context/project_status.md`, `context/templates/PHASE_CHECKLIST.md`, `context/templates/PHASE_CHAT_KICKOFF_TEMPLATE.md`, and `scripts/scaffold_phase.py`.
- **`/promote_done` command added.** Automates the two post-merge steps after a promotion PR merges on GitHub: `git checkout develop && git pull` then `pytest -q`. Replaces a printed human reminder with a machine-enforced sequence. Custom Claude Code slash commands.
- **Latest Day Trades row added to dashboard.** Parallel `daily_count` dict in `write_dashboard()` tracks trade count per day. `Latest Day Trades (<date>)` row inserted immediately after `Latest Day P/L` row — count visible alongside P/L without manual workbook lookup. New test assertion confirms both rows present with correct values.
- **10 deferred AC checkboxes verified and recorded.** A3.1 (3 items), A3.2 (5 items), A4 (4 items) — all verified through live pipeline runs; formally checked off. Three COMPLETE phases now show fully checked acceptance criteria.
- **215 tests passing.**

### Phase WF5 — Settings Hook

Eliminated settings.json pollution from Claude Code sessions and unblocked autonomous agent runs.

**Deliverables:**

- **`PreToolUse` hook added to `.claude/settings.json`.** Before any `git add` or `git commit` Bash call, the hook auto-runs `git restore .claude/settings.json`, stripping session-accumulated entries before staging. Uses `$CLAUDE_TOOL_INPUT` and `$CLAUDE_CWD` from Claude Code's hook runtime.
- **15 stale exact-match allow entries replaced with 5 pattern-based entries.** `Bash(git *)`, `Bash(pytest*)`, `Bash(python -m pytest*)`, `Bash(python scripts/*)`, `Bash(source .venv/bin/activate*)` — covers the full autonomous agent phase lifecycle. Claude Code `*` wildcards confirmed; space-before-`*` enforces word boundaries.
- **Autonomous agent runs unblocked.** WF6 `run_phase.py` will run headlessly without approval prompts — all commands it needs are pre-approved via patterns.
- **Custom Claude Code hooks** — `PreToolUse` with Bash matcher, shell command runner, wildcard permission patterns.
- **215 tests passing.**

### Phase WF6 — Agent SDK Orchestrator

Delivered the headless phase orchestrator and spec-capture enhancement enabling fully unattended phase implementation.

**Deliverables:**

- **`scripts/run_phase.py`** — four-step async pipeline using Claude Agent SDK: `phase_start` agent → `implement` agent (reads `NOTES.md` spec) → hard pytest gate → `phase_close` agent. Single command drives a full phase lifecycle without a human present. Correct Agent SDK API: `isinstance(msg, AssistantMessage)` → iterate `msg.content` for `TextBlock` instances. `permission_mode="bypassPermissions"` for headless operation. 1 retry on transient failure; structured failure reports to `artifacts/logs/`.
- **`/phase_start` step 5b** — spec capture: after scaffold, writes spec content from current message or prior conversation context verbatim to `NOTES.md`. `run_phase.py` reads it as the implementation prompt. No manual file creation needed. Custom Claude Code slash command enhancement.
- **`pyproject.toml`** — `claude-agent-sdk` added to dev dependencies.
- **215 tests passing.**

### Phase WF7 — Daily Analysis Command

Delivered the first AI-assisted daily performance intelligence command — quantitative metrics computed in Python, qualitative observations generated by Claude.

**Deliverables:**

- **`/daily_analysis` command** (`.claude/commands/daily_analysis.md`) — 5-step command: parse date arg → run Python metrics script → generate AI qualitative observations → print formatted summary → save JSON + Markdown artifacts. Optional `--date YYYY-MM-DD` flag; defaults to today.
- **Quantitative metrics engine** (inline Python script). Reads `trades_derived` from `journal.xlsx`, computes: net P&L, session length, cumulative P&L curve, day high/low + times, went-positive flag, max drawdown (peak-to-trough with root-cause attribution), max run-up (trough-to-peak), long/short breakdown (count, P&L, win rate, avg P&L), oversized positions (≥200 shares), opening range analysis (6:30–7:00 PST: trade count, drawdown concentration, ORB setup detection).
- **AI qualitative observations layer.** Claude reasons over the chronological `_trade_list` to generate: directional bias assessment (bool), chasing detection (bool), discipline notes (size control + revenge trading + stopping point quality), and a two-sentence verdict (what was done well + top improvement).
- **Dual artifact output.** `artifacts/trading_analysis/YYYY-MM-DD.json` (machine-readable, schema-stable, queryable by future commands) + `YYYY-MM-DD.md` (verbatim human-readable summary). Foundation for `/weekly_review` and `/performance_trends` commands.
- **215 tests passing.** WF-track — no domain/adapter/schema changes.

### Cross-Cutting Architecture

- **Clean architecture.** Four-layer separation: `core_os/` (domain-agnostic framework), `domain/` (canonical models), `adapters/` (broker-specific), `scripts/` (CLI entrypoints). Strict dependency rules: domain never imports from adapters or framework.
- **Governance workflow.** Branch hierarchy: `feature/* → integration → develop → main`. Architect Checkpoint checklist required on every PR (boundary cleanliness, invariant enforcement, blast radius assessment, next-phase readiness). Automated PR preparation pipeline (`scripts/pr_prepare.py`) enforces governance rules before any code review: diff scope, restricted-path guard, pytest passage, and template compliance.
- **Safety infrastructure.** File-based kill switch (overrides all logic). Allowlist system with fail-closed defaults (nothing permitted by default). Schema-first input/output validation using JSON Schema.
- **Audit system.** Append-only JSONL audit trail. Automatic redaction of sensitive fields (password, token, api_key, credential). Input/output persistence with deterministic hash-based filenames.
- **Test discipline.** 922 lines of test code. 40+ test cases. 38% test-to-code ratio. Tested against 2,470+ real production fills.

### Phase WF8 — Daily Intelligence Enhancement

Extended the daily analysis system with discipline tracking, weekly aggregation, pre-market briefing, and historical backfill capabilities.

**Deliverables:**

- **Extended `/daily_analysis` command.** Added `discipline_improved` (Yes/No/N/A) field comparing current session to prior JSON artifact, `tomorrow_action_items` (1–3 concrete action items), and `avg_win`/`avg_loss` per side — all included in JSON artifact and printed summary.
- **`/weekly_analysis` command with `--all-time` flag.** Reads daily JSON artifacts for a target week (or all sessions with `--all-time`); computes day-of-week breakdown, long/short direction profitability, OR activity rollup, discipline metrics, and expectancy (`win_rate × avg_win + loss_rate × avg_loss`) sourced directly from `trades_derived` for accuracy. Week Wrap section generated on Fridays.
- **`/morning_report` command.** Generates Telegram-ready pre-market brief from prior session JSON. Surfaces key flags (chasing detected, oversized positions, discipline regression), carry-forward action items, and a generated Today's Focus sentence.
- **`scripts/backfill_analysis.py`.** Offline quantitative JSON backfill for all historical trading dates. Idempotent by default; `--force` to overwrite. Processed 46 historical dates on first run, 0 errors.
- **`--spec-file` in `run_phase.py`.** Added `argparse`-based CLI with optional `--spec-file <path>`. Reads spec from file, writes to NOTES.md before implement step. Fully backward compatible.
- **Data pipeline forensics.** Diagnosed silent journal duplication bug caused by TOS timezone change (PT→ET on export) invalidating all 5,251 SHA-256 fill_ids. Identified Net Price precision as a second independent failure source. Restored journal without data loss; designed A4.2 hotfix to normalize both issues.
- **Custom Claude Code slash commands**: `weekly_analysis.md`, `morning_report.md` — both following the established numbered-step + Python-code-block command pattern.

### Phase A4.2 — fill_id Normalization

Diagnosed and eliminated a class of silent fill deduplication failure caused by SHA-256 hash sensitivity to raw string representation. Two independent sources: TOS timezone drift on export (PT→ET shifts every Exec Time string) and Net Price decimal precision changes between export sessions.

**Deliverables:**

- **`compute_fill_id` hardened against timezone and precision drift.** `Exec Time` normalized to UTC ISO string before hashing — same physical moment always produces the same hash regardless of TOS export timezone. `Price` and `Net Price` rounded to 4dp — absorbs precision changes between exports. Both normalizations fail-safe: raw string fallback on parse error, never crash.
- **`--source-tz` propagated through the full pipeline.** `import_fills`, `run_daily_update.py`, and `update_journal_from_export.py` all accept and thread `source_tz` (default `"America/Los_Angeles"`). Single flag at CLI entry, no hidden defaults.
- **`scripts/migrate_fill_ids.py`.** One-time migration recomputes all existing fill_ids using `source_tz="America/Los_Angeles"` (original import timezone). NaN representation mismatch (openpyxl `None` vs pandas `float('nan')`) caught and fixed during validation. Ran successfully: "Migrated 5251 fill_ids".
- **3 new test cases.** Same-moment-different-timezone → same fill_id; same-price-different-precision → same fill_id; malformed Exec Time → valid 64-char hash, no exception.

### Phase A4.3 — Day-Bounded FIFO & Content-Based Deduplication

Diagnosed and eliminated a two-layer pipeline failure: (1) TOS YTD re-exports included 163 historical fills with slightly different `Net Price` precision that bypassed fill_id deduplication; (2) the FIFO engine's cross-day position carry-over amplified those phantom fills into a cascading month-long corruption (-344 TSLA by March, 0 trades derived, dashboard frozen at February 27).

**Deliverables:**

- **Content-based secondary deduplication in `import_fills()`.** After the fill_id check, a second pass computes a content key excluding `Net Price`. Re-exports of the same fill with different decimal precision are recognized and skipped — no fill_id changes, no migration required.
- **Day-boundary reset in `derive_trades()`.** At each calendar day boundary, any open positions from the previous day are logged as warnings and cleared. Acts as a safety net if deduplication fails.
- **`validate_daily_flat` downgraded to warn-only.** Structural fix in the engine makes hard-abort unnecessary; diagnostic output preserved.
- **5 new test cases.** `TestContentDedup`: Net Price precision drift skipped; two identical fills both imported then both skipped on re-run. `TestDayBoundedFIFO`: residual reset, clean-day non-regression, multi-symbol independence.
- **Journal accuracy verified.** 2,229 pre-3/25 trades and net P/L match known-good reference journal exactly after cleanup.

---

### Phase WF9 — Monthly Analysis Command

Completed the daily→weekly→monthly intelligence hierarchy by adding `/monthly_analysis` — a command that aggregates daily JSON artifacts into a full monthly view and saves the result to `artifacts/monthly_analysis/YYYY-MM.md`.

**Deliverables:**

- **`/monthly_analysis` command.** Accepts optional `--month YYYY-MM` (defaults to current month). Python loader computes total P&L, win/loss days, trade count, best/worst day, avg daily P&L, direction profitability, per-trade expectancy from `trades_derived`, and all discipline metrics from daily JSON artifacts.
- **Outlier-capped P&L section.** Loss days floored at -$250; raw, capped, and delta always shown. When delta > $200, the Month Wrap explicitly flags that one or more catastrophic days are distorting the headline.
- **Week-by-week breakdown.** Days grouped by ISO week using `date.fromisocalendar()`; each week shows P&L, day count, and trade count with explicit Monday–Friday date range.
- **Opening Range Analysis section.** OR window (6:30–7:00 PST) isolated to show gross loss, gross win, net P&L, and drawdown-concentrated day count for the month. Verified March 2026: OR Net P&L -$622.06 on 17/18 concentrated days.
- **Backwards-compatible schema evolution.** `/daily_analysis` updated to persist `or_total_loss`, `or_total_win`, `or_net_pnl` in the artifact going forward. Journal-query fallback computes same values retroactively for months predating the change — no historical re-runs required.
- **Prior month comparison.** Parses the prior month's `artifacts/monthly_analysis/YYYY-MM.md` artifact when available — shows P&L delta, avg daily delta, and chasing rate delta. Gracefully renders "(no prior month data)" when not found.
- **Custom Claude Code slash commands.** `.claude/commands/monthly_analysis.md` and `.claude/commands/daily_analysis.md` updated following the numbered-step + Python-code-block command pattern.

---

### Phase WF10 — Daily Reminder Command

Completed the pre-session coaching layer with `/daily_reminder` — a command that synthesizes recurring behavioral violations across the last N sessions into standing rules with quantified violation-rate evidence.

**Deliverables:**

- **`/daily_reminder` command.** Accepts `--date YYYY-MM-DD` (defaults to today) and `--sessions N` (defaults to 10). Python loader loads last N JSON artifacts strictly before the target date; computes chasing rate, OR drawdown rate, and discipline trend from both qualitative and quantitative sessions.
- **Dual session counting.** Sessions with qualitative data contribute to `action_items_all` and `verdicts_all`; all sessions contribute to violation-rate denominators. Prevents denominator shrinkage that would exaggerate rates when qualitative sessions are scarce.
- **Hardcoded verbatim sections.** CHASING DEFINITION and 3 STANDING RULES (direction limit, size gate, opening range) are fixed literal text blocks — not subject to Claude paraphrase or variation across runs.
- **CRITICAL/WARNING/OK pattern alerts.** Each rule's violation rate classified (>60% CRITICAL, 30–60% WARNING, <30% OK); CRITICAL alerts sorted first; each alert cites the most recent concrete example from sessions data.
- **Telegram-ready format.** Plain text, ≤60 chars per line, ALL CAPS headers, no markdown symbols.
- **Custom Claude Code slash commands.** `.claude/commands/daily_reminder.md` following the numbered-step + Python-code-block command pattern.

---

### Phase WF11 — WF Cleanup Bundle

Wired the `/daily_update` slash command to the Schwab-aware pipeline and added per-step timing to the autonomous orchestrator.

**Deliverables:**

- **`/daily_update` rewrite.** Command now calls `run_daily_update.py` directly. Detects `SCHWAB_CLIENT_ID` in env — Schwab path if set, `--csv` fallback if not. Clear error with remediation steps when neither is available.
- **`run_phase.py` per-step timestamps.** Every stage logs `[started HH:MM:SS]` and `[elapsed Xm Ys]`. Phase execution time is now visible in every log without external timers.
- **Backlog updated.** Weekly and monthly JSON sidecar items added to `project_status.md`; WF11 launchd entry renamed WF12.
- **Custom Claude Code slash commands.** `.claude/commands/daily_update.md` rewritten to use Schwab-aware routing.

---

### Phase A5 — Schwab API / TOS Pull

Eliminated the last manual step in the daily pipeline by replacing the TOS CSV export with a Schwab Developer API adapter. Delivered intraday 1-min OHLCV bar data storage for A6 setup classification.

**Deliverables:**

- **`adapters/broker/schwab/` package.** `oauth_client.py` manages OAuth 2.0 token lifecycle (refresh, caching, `from_env()`). `api_client.py` provides `get_transactions()` and `get_price_history()` with pagination. `transaction_mapper.py` maps Schwab API JSON to canonical `Fill` objects; `fill_id = schwab_<activityId>` for collision-free coexistence with existing SHA-256 CSV fill_ids.
- **`scripts/schwab_fetch_fills.py`.** Daily fill fetch with `--date`, `--since`, `--dry-run` flags. Calls `import_fills_from_objects()` — no CSV parsing required.
- **`scripts/schwab_fetch_bars.py`.** Fetches 1-min OHLCV bars for all symbols traded on a date; saves to `artifacts/market_data/YYYY-MM-DD/<SYMBOL>_1min.json` for deterministic A6 replay.
- **`scripts/schwab_auth.py`.** One-time CLI for OAuth authorization code exchange; prints `SCHWAB_REFRESH_TOKEN` for user to add to `.env`.
- **`import_fills_from_objects()`.** New entry point in `import_to_excel.py` accepting `list[Fill]` directly; shares all dedup logic with `import_fills()`; 0 changes to existing CSV path.
- **`run_daily_update.py` updated.** Checks `SCHWAB_CLIENT_ID` in env — Schwab path if present, CSV fallback with warning if absent. Fully automated when `.env` is configured.
- **`config/schwab_config.template.json`.** Documents required `.env` keys and 5-step setup without containing credential values.
- **28 new tests.** Transaction mapper and OAuth client fully covered; all HTTP mocked — no real API calls in CI. 251 total tests passing.

### Phase A5.1 — Dashboard Gross P/L, Commissions, and Fees

Resolved a visible discrepancy between the journal dashboard and broker app after Schwab API (A5) introduced regulatory fees absent from TOS CSV exports.

**Deliverables:**

- **Three new dashboard rows** in the Latest Day section: Gross P/L, Commissions, Fees — each computed per day from the respective trade fields. Net P/L row preserved unchanged.
- **`daily_commission` dict** added to `write_dashboard()` alongside existing `daily_gross` and `daily_fees` aggregations. Commissions capture options per-contract charges; fees capture regulatory costs (SEC fee + FINRA TAF).
- **Full reconciliation:** Dashboard now matches broker statement exactly — gross visible, fee breakdown transparent, net derivable by inspection.

### Phase A5.2 — Options Tracking

Made options fills visible on the dashboard for the first time via a cash-flow-basis section.

**Deliverables:**

- **`raw_spread: Optional[str] = None`** added to the `Fill` dataclass — backward-compatible field; no migration required.
- **`fill_reader.py` extended.** Populates `raw_spread` on every Fill regardless of `stock_only` mode. Options fills identified by `raw_spread != "STOCK"`.
- **`write_dashboard()` extended.** Accepts `options_fills=None` (backward-compatible). When options fills are provided, appends "Options (cash flow basis)" section with 3 rows: Contracts Traded (all-time), Net Premium (all-time), Latest Day Net Premium.
- **Cash flow formula.** `side_sign × price × quantity × 100 − commission − fees`. SELL = positive inflow; 100x multiplier converts per-share to per-contract. Labeled as "cash flow basis" — no FIFO, no per-contract cost basis (option symbol unavailable in raw fills).
- **`run_daily_update.py` updated.** Reads all fills, filters to options, passes to `write_dashboard`. Print message shows options fill count.
- **251 tests passing.** No existing tests modified; new behavior covered by updated `test_run_daily_update.py`.

### Phase A5.3 — Schwab OAuth Refresh Token Persistence

Fixed the OAuth refresh token expiry bug that silently killed the daily launchd pipeline after 7 days.

**Deliverables:**

- **`_refresh_access_token()` persists new token.** After each successful refresh, if `refresh_token` is in the response, calls `dotenv.set_key(env_path, "SCHWAB_REFRESH_TOKEN", new_token)`. Token chain is now self-renewing on every pipeline run.
- **`env_path` threaded through `__init__` and `from_env()`.** `from_env()` resolves repo root `.env` by default; callers can override for testing. Fail-safe: `set_key` only fires if path is set and file exists.
- **5 new unit tests.** Covers: set_key called, set_key not called (no token in response), set_key not called (env_path=None), set_key not called (file missing), from_env wires env_path correctly.
- **Zero regressions.** All pre-existing tests pass.

### Phase WF12 — launchd + Telegram + MEMORY.md Injection

Completed the final automation layer: daily pipeline runs unattended; morning report delivered to Telegram pre-market.

**Deliverables:**

- **launchd plist templates.** `config/launchd/*.plist.template` for daily update (17:30 PST) and morning report delivery (06:15 PST). `__VENV_PYTHON__` and `__REPO_ROOT__` placeholders resolved at install time — no machine-specific paths committed.
- **`scripts/install_launchd.py`.** Resolves templates against `sys.executable` and repo root; writes to `~/Library/LaunchAgents/`; runs `launchctl load`. One-command setup.
- **`scripts/send_morning_report.py`.** Reads `artifacts/morning_reports/YYYY-MM-DD.txt`; posts to Telegram Bot API. Fail-closed: exits non-zero with descriptive error if token/chat ID missing or report file absent. 4000-char truncation guard.
- **MEMORY.md injection in `run_phase.py`.** System prompt now includes MEMORY.md when present. Path derived at runtime from repo root encoding — no hardcoded user paths. Logs `[memory] Loaded N chars` on every autonomous run.
- **`.env.template` updated.** `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` documented.

### Phase WF13 — Full Daily Pipeline Automation

Extended the launchd automation to deliver LLM-written trading analysis to Telegram daily without any human interaction.

**Deliverables:**

- **`scripts/run_daily_pipeline.py`.** 6-step post-market pipeline: daily_update (subprocess) → /daily_analysis (Agent SDK) → /weekly_analysis (Agent SDK) → /morning_report for tomorrow (Agent SDK) → send daily_analysis to Telegram → send weekly_analysis to Telegram. Single log file per run in `artifacts/logs/`.
- **launchd schedule updated.** Plist template changed from 17:30 to 13:15 PST; `ProgramArguments` updated to `run_daily_pipeline.py`. `python scripts/install_launchd.py` reinstalls both jobs.
- **LLM observations automated.** Chasing detection, discipline notes, verdict, and action items generated by Claude Agent SDK on every weekday — no manual Claude Code session required.
- **Graceful degradation.** Pipeline exits 1 only if `run_daily_update.py` fails (stale data = no analysis). Missing Telegram credentials log a warning and exit 0 — dev environments work without credentials.

---

### Phase WF15 — Morning Report Weekend Skip Fix

Fixed the Monday morning Telegram gap: Friday's pipeline was writing Saturday filenames (`today + 1`), which the 06:15 weekday send job never finds on Monday. One-line weekday check added to `run_daily_pipeline.py` — Friday uses `+3 days` (Monday), all other weekdays use `+1 day`. Zero regressions; WF-track only.

### Phase WF14 — Monthly P&L Table

Added an "All-Time Monthly P&L" section to `/monthly_analysis`, surfacing historical context that previously required a separate dashboard lookup.

**Deliverables:**

- **Historical P&L table.** Every month in `trades_derived` shown in chronological order with net P&L. Current month marked with `←` marker for instant orientation.
- **Dashboard-consistent values.** Reads from `trades_derived` grouped by `open_timestamp` calendar month — same source and logic as the journal dashboard, so values never diverge.
- **Fail-open design.** Computation wrapped in try/except; any failure sets `monthly_pnl = []` and omits the section silently. Rest of analysis output is unaffected.
- **Included in saved artifact.** Section appears in `artifacts/monthly_analysis/YYYY-MM.md` automatically — no extra save step needed.

### Phase A6 — Tagging, Rule Compliance & Decision Quality

Extended the trade data model with 14 auto-computed classification tags and 2
preserved manual fields, enabling systematic analysis of where edge lives and where
drift occurs.

**Deliverables:**

- **`domain/trading/journal/tag_engine.py`.** 828 LOC implementing 12 auto tags: `auction_state`, `setup_tag` (ORB/ORB_trap/VWAP_reclaim/momentum/countertrend), `location_tag`, `market_state`, `acceptance_type`, `setup_quality` (0–6), `vwap_condition`, `entry_type`, `decision_quality`, `trade_allowed` (rule compliance), `mae`, `mfe`. Reads 1-min bar files saved by A5.
- **Fail-open bar loading.** Missing/unreadable bar files return `None`; all bar-dependent tags default to `""` or `0.0`. Pipeline never aborts due to missing market data.
- **Snapshot-before-clear preservation.** `export_trades()` snapshots `execution_quality` and `mistake_tag` (manual-only fields) by `trade_id` before clear-and-rewrite. Merged back after auto-tag computation. Idempotent across re-runs.
- **28-column trades_derived schema.** Extended from 14 → 28 columns with backwards-compatible header validation. Columns 15–28 cover all tag fields.
- **53 unit tests.** Covers all 5 tag categories (auction, setup, location, market, acceptance), setup_quality scoring, decision_quality, trade_allowed rules, MAE/MFE, and snapshot idempotency. 309 total tests; all passing.
- **Pipeline wired.** `journal_derive_trades.py` calls `compute_tags()` after FIFO, before export.

### Phase WF16 — Session Forensic Analysis (Complete)

Delivered deep post-session analysis going beyond `/daily_analysis` with a
two-layer Python + LLM architecture.

**Deliverables:**

- **`scripts/session_forensic.py`.** Standalone computation script producing
  intraday timeline, hourly breakdown, direction split, worst-5 trades with
  FIFO annotation, four rule simulations (stop-at-N, skip-OR, hard stops at
  -$300/-$500), and A6 tag summary with per-criterion setup quality breakdown.
  Exposes `run_session_forensic()` as a public API and `--json` mode for the
  slash command. Fail-open: missing journal or no-trade dates produce a clear
  message with no crash.
- **`/session_forensic` slash command.** Calls Python script for computed data,
  generates LLM observations (2-3 sentences, ≤60 chars/line) adapted for
  Red/Green/Flat sessions with A6 tag context when available.
- **Pipeline auto-trigger.** `run_daily_pipeline.py` reads `net_pnl` from the
  daily_analysis JSON artifact; if |net_pnl| ≥ $200, runs forensic and appends
  to Telegram payload with a clear divider.
- **23 unit tests.** Cover all simulation helpers, verdict logic, oversized
  annotation, timeline inflection points, and fail-open behavior. 332 total
  tests; all passing.

### Phase WF17 — Real-Time Setup Alerting (Complete)

Replaced the manual TOS screenshot → ChatGPT → checklist workflow with an
autonomous polling daemon that sends formatted Telegram alerts with TRADE /
NO-TRADE / UNCERTAIN recommendations even when charts are not open.

**Deliverables:**

- **`scripts/setup_detector.py`.** 700-LOC polling daemon. Fetches 1-min bars
  from Schwab API every 60s during market hours (6:25–13:05 PST weekdays).
  Detects 4 patterns: VWAP acceptance, VWAP rejection, range breakout, VWAP
  reclaim. Deduplicates with 10-bar cooldown and $0.25-bucketed reference
  levels. Looks up A7 edge data via `lookup_edge()`. Sends formatted Telegram
  push. Kill switch (`config/STOP_TRADING`) aborts at startup and each cycle.
  `--dry-run` mode prints to stdout for testing.
- **Bar fetch pipeline wiring.** Added steps 1.5 (`backfill_bars.py`) and 1.6
  (`journal_derive_trades.py`) to `run_daily_pipeline.py` as fail-open steps.
  Permanently fixes silently-empty tag columns (location_tag, setup_tag,
  acceptance_type, market_state, vwap_condition) that degraded tag coverage
  on every daily pipeline run.
- **launchd template.** `config/launchd/com.raheem.agentos.setup_detector.plist.template`
  fires daemon at 6:25 PST weekdays; script loops internally until 13:05.
- **34 unit tests** across 8 classes. All synthetic bar data, no live API calls.
  391 total tests; all passing.

### Phase WF18 — Failed Breakout Detection (Complete)

Extended real-time setup alerting with failed breakout (trap) detection: when a
prior `range_breakout` alert fires and price subsequently reverses through the
breakout level, a `failed_breakout` alert fires in the opposite direction. Pattern
actively traded by user; A7 edge data applies immediately via matching `acceptance_type`.

**Deliverables:**

- `detect_failed_breakout(bars, recent_alerts, bar_index)` — scans recent alerts for
  range breakouts within the cooldown window; fires opposite-direction trap alert when
  price closes back through the reference level.
- Dedup key `("failed_breakout", direction, bucket)` distinct from `("range_breakout", ...)`
  — both original and trap alerts coexist in `recent_alerts` without collision.
- `detect_setups()` updated with `recent_alerts` and `bar_index` params; `main()` call
  site updated accordingly.
- `format_alert()` pattern label added: "Failed Breakout (Trap)".
- 6-test `TestDetectFailedBreakout` class — LONG trap, SHORT trap, no-prior-breakout,
  price-holds-above, dedup-key-distinct, cooldown-window-boundary.

---

### Hotfix WF17-HF2 — Setup Detector Caffeinate Fix (Complete)

Diagnosed polling gaps of 26–70 minutes caused by macOS idle sleep interrupting
`time.sleep()`. Fixed by wrapping the daemon with `/usr/bin/caffeinate -i` in the
launchd plist — prevents idle sleep during market hours with no daemon code changes.

---

### Hotfix WF17-HF1 — Setup Detector Launchd & Timezone Fixes (Complete)

Fixed three issues discovered on first live trading day: stdout buffering preventing
log output (`PYTHONUNBUFFERED=1`), timestamps 1 hour behind due to hardcoded UTC-8
offset (replaced with `datetime.now()` for automatic PST/PDT handling), and launchd
firing at 7:25 AM PDT instead of 6:25 AM PDT (corrected UTC fire time from 14:25 to
13:25).

---

### Phase WF19 — Schwab OAuth Token Keepalive & Failure Alerting (Complete)

Built proactive OAuth keepalive and immediate Telegram alerting for Schwab OAuth failures.
`schwab_token_keepalive.py` runs as step 0 of the daily pipeline, calling `get_access_token()`
each trading day to continuously reset the 7-day refresh token expiry window. Added
`_send_telegram_alert()` to `schwab_fetch_fills.py` and split `OAuthError` from generic
exceptions in `setup_detector.fetch_latest_bars()` — deduplication flag ensures exactly
one Telegram alert fires per daemon lifetime. Pipeline integration is fail-open: keepalive
failure sends the alert but does not abort analysis and report steps. 8 new tests; full
suite 405 passed.

### Phase WF20 — Journal Backup via rsync (Complete)

Added a launchd plist template (`com.raheem.agentos.journal_backup.plist.template`) on MacBook
that rsyncs `data/` from Mac Mini to MacBook daily at 1:30 PM PST (Mon–Fri), 15 minutes after
the Mac Mini daily pipeline completes. Uses `rsync -av --delete` with four placeholder
convention for host, user, and repo paths. Zero Python code changes (WF-track); full suite
405 passed.

### Phase WF30 — Alert Outcome Feedback Loop (Complete)

Closed the feedback loop between `replay_alerts.py` outcomes and the A7 edge engine,
unblocking A12 automated trading. Added 4 nullable replay outcome columns to `Alert` model
+ Alembic migration. `replay_alerts.py` now persists `replay_outcome`, `replay_pnl_per_share`,
`replay_pnl_dollar`, `replay_exit_price` to the alerts table after computing; idempotent on
re-run. Added `--backfill` flag for one-time historical backfill (90 alerts since Jan 2026).
New `compute_pattern_edge()` in `compute_edge_table.py` groups replayed alerts by
`pattern_type + direction`, applies MIN_PATTERN_SAMPLE=15 guard, and saves
`artifacts/edge_table/pattern_edge.json`. `setup_detector` loads pattern edge at startup
(fail-open if missing) and checks it before tag-based edge lookup —
pattern edge → tag edge → UNCERTAIN priority chain. 21 new tests; 573 total passing. WF-track.

### Phase WF29 — Journal Integrity Check (Complete)

Added a daily automated verification system that confirms bars.db (SQLite) matches journal.xlsx
during the A11 dual-write transition period. Runs 5 checks: fill count SQLite vs xlsx, trade
count SQLite vs xlsx, pipeline error scan (launchd log grep for ERROR/Traceback), manual field
preservation (execution_quality, mistake_tag), and P&L delta between `get_summary` MCP tool
computation and the xlsx dashboard. Sends a Telegram report daily at 1:45 PM PST via launchd
on Mac Mini. WF-track; no domain changes.

### Phase WF21 — Claude Session Pre-flight Check for Pipeline (Complete)

Added a pre-flight `claude --version` session check to `run_daily_pipeline.py` before any
Agent SDK calls. Uses `shutil.which` with an expanded PATH to locate the claude binary in
launchd's minimal environment. Session expiry triggers an immediate Telegram alert and clean
exit 1 — eliminates cryptic mid-pipeline SDK failures. Fail-open on Telegram (missing creds
→ skip alert, still exit). WF-track; 412 tests pass.

### Phase WF22-HF1 — Test Suite Hardening: OAuth Mock Gap Fix (Complete)

Fixed 7 environment-dependent test failures in `test_run_daily_update.py` by patching `os.getenv` to return `None`, ensuring tests never invoke real Schwab API regardless of environment. Full suite now 434/434.

### Phase WF22 — Alert Journal: Persistent Alert Storage and Replay (Complete)

Added `Alert` ORM model (18 columns) to `core_os/db/models.py` alongside the existing `Bar`
model. `setup_detector.py` now persists every fired alert to SQLite in a fail-open wrapper —
daemon uptime not blocked by journal writes. Added `replay_alerts.py`: queries alerts + bars
for a date, matches alerts to nearest bar (within 90s), simulates 5-bar exit P&L (100 shares),
saves to `artifacts/alert_replay/YYYY-MM-DD.md`. Wired into `run_daily_pipeline.py` as step
2c with Telegram delivery. 22 new tests; System Architecture section added to
`context/project_status.md`. WF-track; full suite passes.

### Phase WF27 — Intraday P&L: MCP Tool + Telegram /status (Complete)

Added live intraday FIFO P&L to two delivery channels. `_compute_intraday_pnl()` in
`journal_mcp_server.py` matches BUY/SELL fills chronologically and returns realized P&L,
open position, win/loss breakdown. Exposed as a 7th MCP tool (`get_intraday_pnl`) for
Claude queries. `scripts/telegram_bot.py` — a long-polling Telegram bot — imports the same
function and replies to `/status` commands from the user's phone. Kill-switch-aware;
CHAT_ID-filtered (strangers silently ignored); launchd plist template for 24/7 operation.
17 new tests; 512 total pass.

### Phase WF26 — Log Timestamps: Remaining 21 Scripts (Complete)

Completed timestamp standardization across the full `scripts/` directory — 21 scripts updated with
`_log(msg, error=False)` helpers (`HH:MM:SS` prefix, stderr routing for errors). Every operator
log line is now time-correlated. Implemented inline in VS Code to avoid claude.ai session limits. 456 tests pass.

### Phase WF25 — Log Timestamps: All Launchd-Managed Scripts (Complete)

Extended the `_log(msg, error=False)` timestamp pattern from WF24 to all four remaining
launchd-managed scripts: `run_daily_pipeline.py`, `journal_backup.py`, `send_morning_report.py`,
`run_autonomous_scheduler.py`. All bare `print()` calls replaced; consistent `[script_name] HH:MM:SS`
format now across all daemon log files. 456 tests pass.

### Phase WF24 — Setup Detector Logging Timestamps (Complete)

Added `_log(msg, error=False)` helper to `scripts/setup_detector.py` that prepends `HH:MM:SS`
timestamps to every log line. Replaced 15 bare `print()` calls; error lines routed to stderr,
info lines to stdout. Added `TestLogTimestamp` class (3 tests). 456 total pass.

### Phase WF23 — Autonomous Scheduler: Backlog-Driven Headless Phase Execution (Complete)

Closed the final manual gap in the autonomous execution pipeline. Added `scripts/backlog_reader.py`
(pure-function regex parser; reads `context/project_status.md`, returns next pending phase as
`(phase_id, slug)`), `scripts/run_autonomous_scheduler.py` (kill-switch-first orchestrator;
reads backlog, launches `run_phase.py --auto-pr`), and extended `run_phase.py` with `--auto-pr`
flag that fires `gh pr create` automatically using `pr_draft.md` + `pr_title.txt`. Added
`config/launchd/com.raheem.agentos.autonomous_scheduler.plist.template` (weekday 08:00 schedule).
19 new tests; 453 total pass. Human action now limited to GitHub PR merge only.

---

## Technical Skills

| Category | Detail |
|---|---|
| Languages | Python 3.10+ |
| Data | pandas, openpyxl, CSV/Excel pipelines |
| Architecture | Domain-driven design, clean architecture, adapter pattern |
| Testing | pytest, integration testing, determinism verification |
| CI/CD | GitHub Actions, branch protection, PR-gated merges |
| Financial | Decimal precision, timezone-aware timestamps, broker data normalization |
| Security | Fail-closed defaults, schema validation, kill switch, audit logging, OAuth 2.0 |
| Automation | PR validation pipeline, rule-based AC patching, subprocess git automation, Claude Code slash commands, broker API integration |

---

## Metrics

- **Codebase:** ~4,530 LOC production, ~2,300 LOC tests
- **Test cases:** 390 (excluding 7 pre-existing failures in unrelated test module)
- **Production data:** Verified against 1,685 tagged trades (Mar 5 2026+) and 1,719 closed trades
- **Determinism:** 100% reproducible — same input always produces same output
- **Silent failures:** Zero — all errors explicit with context

---

## Roadmap (Future Phases)

The following phases are designed but **not yet implemented:**

| Phase | Scope | Status |
|---|---|---|
| A6 | Tagging & Rule Compliance — auto-computed from intraday bar data | Complete |
| A7 | Analytics & Performance Intelligence — edge table, lookup_edge(), /edge_analysis | Complete |
| A8 | SQLite Bar Migration — SQLAlchemy ORM + Alembic; tag_engine reads SQLite first, falls back to JSON | Complete |
| A9 | Intraday Fills Daemon — fills_daemon.py polls Schwab every 60s; schema-gated intraday_fills SQLite table; kill switch + input snapshots | Complete |
| A10 | MCP Server for Journal Workbook — journal_mcp_server.py; 6 tools; kill switch + audit; Pacific timestamps; 16 tests | Complete |
| A11 | Journal SQLite Migration — FillRecord + TradeRecord ORM models; Alembic migration; dual-write pipeline; SQLite-first readers; manual field preservation; 3 new MCP tools; 546 tests | Complete |
| WF31 | Level Detection Engine — compute_levels.py (EOD + premarket); DST-aware session filtering; zone clustering with boundary-overlap dedup; significance scoring; guaranteed PDH/PDL/PDC output; chop zone detection; Gate 2 (level proximity) in setup_detector; UNCERTAIN Telegram suppression; PDL/PDC combined label for close-at-extreme; 641 tests | Complete |
| WF32 | AI Trade Plan Generation — generate_trade_plan.py; reads WF31 levels + market_state_signals; calls Claude Haiku API; validates response against trade_plan.json schema (fail-closed); Fade/Pullback enforced; schwab_fetch_bars automated via launchd + DB symbol lookup fix; journal_backup moved to MacBook + bars.db excluded; compute_edge_table added to daily pipeline; 682 tests | Complete |
| WF33 | Backtesting Framework — backtest_levels.py + backtest_trade_plan.py; DST-aware session filtering (extended hours exclusion); bar-range fallback for direction when no adjacent level exists; pure-function simulation helpers; configurable target/stop/proximity/min-room; timestamped artifacts; 712 tests | Complete |
| WF34 | Plan-Zone Alert Monitor — plan_monitor.py daemon polls Schwab every 60s, loads trade plan from DB (eod > premarket), fires ranked Telegram alerts (🎯/🔶/🔹) when price enters WF32 setup zones (±0.3% buffer); one alert per setup per session; kill switch; timezone-aware exit at 1:00 PM PST; launchd plist (local-time, caffeinate); 26 tests; 751 total | Complete |
| WF34-HF1 | fills_daemon KeepAlive — plist template: KeepAlive SuccessfulExit=false (restart on crash, not on clean exit); fix /Users/rmac paths; prevents missed trading day fills on daemon crash | Complete |
| WF34-HF2 | journal_backup ThrottleInterval — add ThrottleInterval=0 to plist template; fixes launchd EX_CONFIG throttle that silently stopped the job after 3 fast exits | Complete |
| WF32-HF1 | Trade Plan API Key Isolation — rename ANTHROPIC_API_KEY to TRADE_PLAN_API_KEY in generate_trade_plan.py; prevents run_phase.py Agent SDK from billing API instead of using Claude Code subscription | Complete |
| WF34-HF3 | journal_backup launchd Fix — sleep 15s (minimum runtime); remove inline dict XML comment from plist template (launchd runtime parser rejects it); delete com.apple.macl-locked log files | Complete |
| A8-HF1 | schwab_fetch_bars Direct Bar Table Write — _write_bars_to_db() helper writes bars to SQLite immediately after fetch; fixes gap where bars stranded in JSON caused compute_levels "no bars" failure on days with no trades | Complete |
