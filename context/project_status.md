# Project Status – Core Agent OS

## Project Objective

Build a deterministic, safety-first automation framework (Core Agent OS) to support:

1. Discretionary trading
2. Semi-automation
3. Full automation
4. Expansion into SaaS and additional adapters

Current focus:

**Phase A – Full Discretionary Decision Support System**

Phase A is complete only when:
- Journal updates daily
- Trades are derived deterministically
- Dashboard reflects true P/L
- Tagging workflow is integrated
- Performance analytics are available
- Rule compliance and execution quality are measurable

---

## Long-Term North Star – Agent-Built Systems

This repository is being structured so that agents can safely build and extend systems.

The architectural goal is:

- Deterministic phase boundaries
- Explicit contracts per phase
- Test-backed invariants
- Idempotent workflows
- Clear separation of domain vs adapters
- CI-enforced correctness

Human responsibility:
- Define phase contracts
- Lock invariants
- Approve architectural decisions

Agent responsibility (future state):
- Implement well-specified tasks
- Generate PRs
- Iterate on CI feedback
- Respect invariant contracts

Principle:

Design is human-led.
Implementation is agent-executable.
Correctness is CI-enforced.

Automation increases only after phase contracts are stable.

---

## Repository Structure

Remote: GitHub (Private)

Branches:
- `main` → Production only
- `develop` → Stable staging
- `integration` → Active staging / merge branch
- Feature branches created from `develop`

Branch flow:

`feature/*` → `integration` → `develop` → `main`

Branching & Release Policy:
- New branches created from `develop`
- `integration` may contain unstable merged work from other in-flight feature branches
- `develop` must pass tests and invariants before merging to `main`
- Tags are created only on `main`
- No direct commits to `develop` or `main` (PRs only)

CI:
- GitHub Actions runs `pytest` on PRs and pushes to:
  - `integration`
  - `develop`
  - `main`

---

## System Architecture

> **Architecture section:** This section is the living system overview. Every phase
> that adds a script, daemon, artifact, or pipeline step must update the relevant
> subsection as part of the same PR. Claude updates this automatically during phase_close.

### 1. Overview

Core Agent OS is an autonomous trading intelligence OS running 24/7 on Mac Mini,
combining real-time market alerting, daily post-market analysis, and a phase-governed
Agent SDK that implements features headlessly. It ingests bar data and fills from
Schwab, produces Telegram-delivered reports every trading day, and persists a full
audit trail of every alert and analysis artifact.

### 2. Data Flow

```
Schwab API
  ├── bars (1-min OHLCV) ──→ backfill_bars.py ──→ data/bars.db (bars table)
  ├── fills (intraday)   ──→ fills_daemon.py  ──→ data/bars.db (intraday_fills table)
  │                                                 artifacts/intraday_fills/YYYY-MM-DD/
  └── fills (end-of-day) ──→ journal_import.py ──→ data/journal.xlsx (archive)
                                                    ├── write_fills_to_db()
                                                    │       ↓
                                             data/bars.db (fills table)
                                                    │
                                             journal_derive_trades.py
                                                    ├── export_trades_to_db()
                                                    │       ↓
                                             data/bars.db (trades table)
                                                    └── data/journal.xlsx (dual-write during transition)
                                                         ↓
                                             compute_edge_table.py (SQLite-first)
                                                         ├── artifacts/edge_table/edge_table.json
                                                         └── artifacts/edge_table/pattern_edge.json
                                                              (from replayed alert outcomes via alerts table)

compute_levels.py (launchd: EOD 1:05 PM PT + premarket 6:15 AM PT)
  ├── EOD mode: reads bars.db (1-min bars, 15 days), computes price zones
  │    ├── PDH/PDL/PDC/swing highs+lows/multi-touch clusters/VWAP/round numbers
  │    ├── significance scoring (touch count × recency weight + type bonus)
  │    ├── chop zone detection (is_tradeable=false for adjacent high-touch levels within 2×ATR)
  │    ├── writes data/bars.db (levels table) — top 5 zones for next session
  │    ├── writes data/bars.db (market_state_signals table)
  │    └── sends basic Telegram (zone summary)
  └── Premarket mode: reads premarket bars, updates premarket_status (VALID/BROKEN/WATCH)
       └── updates market_state_signals with premarket flush/reclaim/direction/trap signals

generate_trade_plan.py (launchd: EOD 1:10 PM PT + premarket 6:20 AM PT)  [WF32]
  ├── Reads levels + market_state_signals from bars.db
  ├── Calls Claude Haiku API (claude-haiku-4-5-20251001) with structured prompt
  │    └── Prompt caching (cache_control) on system prompt for cost reduction
  ├── Validates response against schemas/trade_plan.json (fail-closed: no Telegram on failure)
  ├── Writes to data/bars.db (trade_plans table) with raw_claude_response for audit
  └── Sends Telegram trade plan (EOD: full plan; premarket: updated plan with key_shift)

backtest_levels.py (manual CLI tool)  [WF33]
  ├── Reads levels + bars tables from bars.db for a date range
  ├── pick_direction: room_up vs room_down to adjacent levels → LONG or SHORT
  ├── find_zone_touch: first bar where price enters the zone (expanded by proximity_pct)
  ├── simulate_trade: entry at zone edge, exits at +target pts or -stop pts
  ├── One trade per day (first qualifying zone touched)
  └── Saves P&L table + summary to artifacts/backtest/levels_YYYYMMDD_HHMMSS.txt

backtest_trade_plan.py (manual CLI tool)  [WF33]
  ├── Reads trade_plans + bars tables from bars.db for a date range
  ├── Loads Claude-generated setups (PRIMARY/SECONDARY/TERTIARY) from setups_json
  ├── Filters: |target_1 - entry| >= --min-room; tries PRIMARY first
  ├── find_zone_touch: same proximity logic as backtest_levels
  ├── simulate_trade: entry at zone edge (zone_high LONG / zone_low SHORT)
  └── Saves P&L table + summary to artifacts/backtest/trade_plan_YYYYMMDD_HHMMSS.txt

setup_detector.py (daemon, market hours)
  ├── reads bars.db (real-time bars via Schwab API)
  ├── reads edge_table.json + pattern_edge.json (fail-open)
  ├── Gate 1: pattern_edge — NEGATIVE_EDGE hard blocks; INSUFFICIENT_DATA falls through
  ├── Gate 2 (WF31): query levels table — price must be in is_tradeable zone with score≥2
  │    └── not at level → UNCERTAIN (stored silently); at level → proceed
  ├── fires Telegram alerts (TRADE only — no noise)
  │    └── UNCERTAIN stored silently; NO-TRADE dropped
  └── writes data/bars.db (alerts table) ──→ replay_alerts.py ──→ artifacts/alert_replay/
                                                  └── persists replay_outcome, pnl cols to alerts table

plan_monitor.py (daemon, market hours)  [WF34]
  ├── Additive alongside setup_detector — monitors WF32 plan zones directly
  ├── Loads today's trade plan from trade_plans table (eod preferred over premarket)
  ├── Parses setups_json → filters LONG/SHORT setups with non-null zone bounds
  ├── Polls Schwab API every 60s for latest 1-min bars
  ├── For each setup: is_in_zone(price, zone_low, zone_high, 0.3% buffer)
  ├── Deduplication: one alert per setup per session (keyed by rank + zone_low)
  ├── Fires Telegram TRADE alert with rank emoji (🎯 PRIMARY, 🔶 SECONDARY, 🔹 TERTIARY)
  ├── Kill switch checked at startup and each poll cycle
  └── Exits cleanly at 1:00 PM PST; launchd (com.raheem.agentos.plan_monitor.plist) fires at 6:30 AM PST weekdays

fills_daemon.py (daemon, market hours)
  ├── polls Schwab transactions every 60s
  ├── validates response against schemas/schwab_transactions.json
  ├── saves raw snapshot → artifacts/intraday_fills/YYYY-MM-DD/HHMMSS_raw.json
  └── upserts into data/bars.db (intraday_fills table, idempotent on external_trade_id)

run_daily_pipeline.py (launchd, 1:15 PM PST weekdays)
  ├── schwab_token_keepalive.py
  ├── run_daily_update.py (fills import + derive trades)
  ├── backfill_bars.py
  ├── journal_derive_trades.py (recompute tags with fresh bars)
  ├── /daily_analysis  ──→ artifacts/trading_analysis/YYYY-MM-DD.{json,md}
  ├── /session_forensic (if |net_pnl| ≥ $200) ──→ artifacts/session_forensic/
  ├── replay_alerts.py ──→ artifacts/alert_replay/YYYY-MM-DD.md
  ├── /weekly_analysis ──→ artifacts/weekly_analysis/
  ├── /monthly_analysis ──→ artifacts/monthly_analysis/YYYY-MM.md
  ├── /morning_report  ──→ artifacts/morning_reports/
  └── Telegram delivery (all reports, every trading day)
```

### 3. Daemons (always-on, Mac Mini)

- **setup_detector.py** — polls Schwab API every 60s, 6:25–1:05 PM PST weekdays.
  Detects VWAP acceptance/rejection, range breakouts, VWAP reclaims. Gate 1 (pattern
  edge) + Gate 2 (level proximity, WF31). Only TRADE alerts sent to Telegram; UNCERTAIN
  stored silently; NO-TRADE dropped. Persists TRADE + UNCERTAIN to `alerts` table.
- **compute_levels.py** — two launchd jobs (`com.raheem.agentos.levels_eod` 1:05 PM PT +
  `com.raheem.agentos.levels_premarket` 6:15 AM PT). Reads 1-min bars from bars.db,
  computes price zones (PDH/PDL/swing/multi-touch/VWAP/round numbers), significance
  scoring, chop zone detection, market state signals. Writes to `levels` +
  `market_state_signals` tables; sends basic Telegram summary.
- **generate_trade_plan.py** — two launchd jobs (`com.raheem.agentos.trade_plan_eod`
  1:10 PM PT + `com.raheem.agentos.trade_plan_premarket` 6:20 AM PT). Reads levels +
  market_state_signals from bars.db, calls Claude Haiku API (WF32), validates JSON
  response against schemas/trade_plan.json, writes to `trade_plans` table with full
  audit trail, sends structured Telegram trade plan. Fail-closed: schema failure →
  no Telegram; no levels → log warning exit clean.
- **fills_daemon.py** — polls Schwab transactions endpoint every 60s, 6:25–1:05 PM PST
  weekdays. Persists fills to `intraday_fills` table in `bars.db`. Schema-gated +
  kill-switch-aware + raw snapshot saved before mapping. Enables intraday "how am I
  trading?" queries via A10 MCP.
- **journal_mcp_server.py** — MCP server (A10, enhanced A11). Runs on Mac Mini; Claude Code connects
  via stdio. Exposes 9 tools: `get_intraday_fills`, `get_trades` (now SQLite), `get_today_summary`,
  `get_edge`, `get_bars`, `get_performance_summary`, `get_intraday_pnl` (WF27 FIFO P&L),
  `get_fills` (A11 fills table), `get_summary` (A11 all-time dashboard metrics from SQLite).
  Kill-switch-aware; all timestamps returned in Pacific time. Wired via `config/mcp_settings_template.json`.
- **telegram_bot.py** — Telegram long-polling bot (WF27). Runs on Mac Mini; listens for
  `/status`, `/kills`, `/help` commands from configured CHAT_ID. `/status` replies with
  live intraday FIFO P&L scorecard. Kill-switch-aware. Wired via
  `config/com.raheem.agentos.telegram_bot.plist.template`.
- **run_daily_pipeline.py** — triggered by launchd at 1:15 PM PST weekdays.
  Full post-market pipeline: fills import → bar fetch → tag computation → all
  analysis reports → Telegram delivery.
- **journal_backup launchd job** — runs on MacBook, rsyncs `data/` from Mac Mini
  daily so MacBook always has a current copy of journal.xlsx and bars.db.

### 4. Key scripts (run on-demand or by pipeline)

- `journal_import.py` — imports fills CSV → journal.xlsx Fills sheet
- `journal_derive_trades.py` — FIFO engine + tag computation → trades_derived sheet
- `backfill_bars.py` — fetches 1-min bars for a date range → bars.db
- `compute_edge_table.py` — computes edge statistics across 13 tag dimensions → edge_table.json
- `session_forensic.py` — deep post-session analysis: timeline, direction split, rule simulations, tag summary
- `replay_alerts.py` — replays a day's setup_detector alerts against bars; computes hypothetical P&L
- `schwab_token_keepalive.py` — proactively refreshes Schwab OAuth token; Telegrams on failure
- `run_phase.py` — Agent SDK orchestrator; drives full phase lifecycle headlessly; `--auto-pr` fires `gh pr create` automatically
- `backlog_reader.py` — reads `project_status.md`, returns next pending phase `(phase_id, slug)` or `None`
- `run_autonomous_scheduler.py` — kill-switch-first; reads backlog, launches `run_phase.py --auto-pr` for fully headless cycles

### 5. Database (`data/bars.db`)

SQLAlchemy ORM + SQLite. Alembic manages migrations. Five tables:
- `bars` — 1-min OHLCV bars per symbol per date (unique on symbol+timestamp)
- `alerts` — every setup_detector alert that fired (pattern, direction, edge, recommendation, dry_run flag)
- `intraday_fills` — fills captured by fills_daemon during trading hours (unique on external_trade_id)
- `fills` — canonical journal fills (A11; unique on fill_id; append-only; dedup key is SHA-256 content hash)
- `trades` — derived trades (A11; unique on trade_id; clear-and-rewrite per date; manual fields execution_quality + mistake_tag preserved)

Post-migration (A11): `journal.xlsx` kept as read-only archive. Pipeline dual-writes to both SQLite and xlsx during transition. Run `python scripts/migrate_journal_to_sqlite.py` after first `alembic upgrade head` to populate historical data.

### 6. Schema validation (`schemas/`)

JSON schemas gate all external API responses before any field is accessed:
- `schemas/schwab_transactions.json` — validates Schwab transaction list from GET /transactions

### 6. Key artifacts

- `artifacts/trading_analysis/YYYY-MM-DD.{json,md}` — daily analysis output
- `artifacts/session_forensic/YYYY-MM-DD.md` — deep session forensic (conditional on |net_pnl| ≥ $200)
- `artifacts/alert_replay/YYYY-MM-DD.md` — setup alert replay with hypothetical P&L
- `artifacts/weekly_analysis/*.md` — weekly performance report
- `artifacts/monthly_analysis/YYYY-MM.md` — monthly performance report
- `artifacts/morning_reports/YYYY-MM-DD.txt` — next-day morning prep
- `artifacts/edge_table/edge_table.json` — A7 edge statistics (consumed by setup_detector)
- `artifacts/logs/` — all pipeline and phase run logs

### 7. Two-machine model

- **Mac Mini** — always-on production host. Runs all daemons and launchd jobs.
  After headless `run_phase.py` completes: `git push` + `gh pr create`.
- **MacBook** — development + governance. All file edits, commits, `/promote`,
  `/promote_done`, PR reviews. Never edit files directly on Mac Mini.

### 8. Governance

Phases follow a strict lifecycle: branch from develop → implement → pytest gate →
career docs + COMPLETE heading → `/pr` → PR to integration → `/promote` to develop.
Phase IDs (WF-track: workflow/tooling; A-track: domain data pipeline) are assigned
sequentially and never reused.

### 9. Planned next phases

- **A8** — SQLite Bar Migration (migrate artifacts/market_data/ JSON → SQLite)
- **A9** — Intraday Fills Daemon (polls Schwab orders every 60s; fills in system intraday)
- **A10** — MCP Server for Journal Workbook (needs A8 + A9; full value on day 1)
- **A11** — Journal SQLite Migration (journal.xlsx → SQLite; enables actual-vs-alert join)

---

## Current Architecture

- `core_os/` → Runtime framework (orchestration layer)
- `domain/` → Business/domain models
- `domain/trading/journal/` → Canonical trading journal models
- `adapters/` → Broker integrations
- `scripts/` → CLI entrypoints

Note:
`core/` was removed and replaced with `domain/trading/journal/` to eliminate confusion with `core_os/`.

---

# Workflow Governance Track (WF)

WF phases are governance-only. They produce context documents, templates, and scripts-only CLI utilities. They do not modify domain logic, adapter code, schemas, or trading invariants. WF phases may run in parallel with the A-track without blocking or disrupting A-track progression.

---

## Phase WF1 – Engineered Workflow Scaffold (COMPLETE)

Objective:
Establish a durable, engineer-controlled scaffolding system for all future phases: a system context document, phase templates, a phase scaffold CLI, and an updated PR template.

Scope:
- `context/ARCHITECT_CONTEXT.md` — single-page layer map, data flow, and model invariant reference
- `context/templates/PHASE_CHAT_KICKOFF_TEMPLATE.md` — copy-paste session kickoff header with placeholders
- `context/templates/PHASE_CHECKLIST.md` — pre/during/end-of-phase checklist
- `scripts/scaffold_phase.py` — stdlib-only CLI; creates `context/phases/<id>_<slug>/` with README, DECISIONS, NOTES, TEST_PLAN
- `.github/PULL_REQUEST_TEMPLATE.md` — appended Files Changed and Phase Definition Reference sections
- `.claude/commands/prime.md` — updated reading list to include `context/ARCHITECT_CONTEXT.md`

Acceptance Criteria:
- [x] `context/ARCHITECT_CONTEXT.md` created; accurately reflects layer boundaries, data flow, and model invariants
- [x] `context/templates/PHASE_CHAT_KICKOFF_TEMPLATE.md` created with clear placeholders and correct file references
- [x] `context/templates/PHASE_CHECKLIST.md` created with Before / During / End sections
- [x] `scripts/scaffold_phase.py` creates 4 template files; guards against overwrite without `--force`; exit 1 on conflict
- [x] `.github/PULL_REQUEST_TEMPLATE.md` retains all original sections with two new sections appended
- [x] `.claude/commands/prime.md` includes `context/ARCHITECT_CONTEXT.md` in reading list
- [x] No domain logic, adapter code, or test logic modified

Verification:
- `python scripts/scaffold_phase.py --phase WF1 --name "Test"` → creates 4 files in `context/phases/wf1_test/`; exit 0
- `source .venv/bin/activate && pytest -q` → 144 passed

---

## Phase WF2 – PR Preparation Automation (COMPLETE)

Objective:
Automate PR package preparation: validate phase existence, enforce WF governance constraints,
optionally run pytest, and generate deterministic PR artifacts (title, body, validation report)
from the actual git diff.

Scope:
- `scripts/pr_prepare.py` — stdlib-only CLI; reads git diff against a base branch, validates
  phase in `context/project_status.md`, enforces restricted-path guard for WF phases, optionally
  runs pytest, writes 3 artifact files to `artifacts/pr_prepare/`
- `tests/scripts/test_pr_prepare.py` — unittest-only test suite; 5 cases; mocks subprocess calls

Out of scope:
WF phases do not modify domain logic, adapter code, schemas, core_os, or trading invariants.

Acceptance Criteria:
- [x] `scripts/pr_prepare.py` exits non-zero on all failure conditions: no diff, phase not found,
      WF restricted-path violation, pytest failure, missing template headings (when --check-template)
- [x] Artifacts (`pr_title.txt`, `validation_report.md`, `proposed_status_patch.diff`) are deterministic:
      same diff state → identical outputs across runs
- [x] WF restricted-path guard applies only to WF phases; A-track phases are not blocked
- [x] `--check-template` validates all 6 required headings in `.github/PULL_REQUEST_TEMPLATE.md`
- [x] Unit tests added to `tests/scripts/test_pr_prepare.py`; `pytest -q` passes
- [x] No domain, adapter, core_os, or schema file modified

Verification:
- `python scripts/pr_prepare.py --phase WF2 --base integration --no-tests` → writes 3 artifacts; exit 0
- `python scripts/pr_prepare.py --phase WF2 --base integration --no-tests --check-template` → all headings found; exit 0
- `source .venv/bin/activate && pytest -q` → 144 + new tests passed

---

## Phase WF3 – Career Portfolio Update (COMPLETE)

Objective:
Update career portfolio documents to reflect implemented phases, delivered capabilities,
and demonstrated skills after each completed phase.

Scope:
- `career/case_study_log.md` — add phase entry with Problem, Design Decision, Outcome, Skills Demonstrated
- `career/resume.md` — add phase section, update skills table and metrics
- `career/resume_executive.md` — add phase to Delivered Phases, update Governance Model
- `career/client_proposal.md` — add phase to Proof Points, update Engagement Model
- `career/client_proposal_executive.md` — add phase to Delivered Results, update Governance Model

Out of scope:
WF phases do not modify domain logic, adapter code, schemas, core_os, or trading invariants.

Acceptance Criteria:
- [x] `career/case_study_log.md` updated with WF2 entry including Skills Demonstrated section
- [x] `career/resume.md` updated with WF2 phase section, Automation skills row, and revised metrics
- [x] `career/resume_executive.md` updated with WF2 in Delivered Phases and Governance Model
- [x] `career/client_proposal.md` updated with WF2 in Proof Points and Engagement Model
- [x] `career/client_proposal_executive.md` updated with WF2 in Delivered Results and Governance Model
- [x] No domain, adapter, core_os, or schema file modified

Verification:
- `git diff --name-only integration...HEAD` → only `career/` and `context/project_status.md` files listed
- `python scripts/pr_prepare.py --phase WF3 --base integration --no-tests` → writes 3 artifacts; exit 0

---

## Phase WF4 – Daily Ops Automation (COMPLETE)

Objective:
Single-command daily journal update from raw TOS export: extract fills, backup workbook,
import idempotently with canonical mapping, derive trades, validate daily flat.

Scope:
- `scripts/extract_trade_history.py` — extracts Account Trade History section from raw
  TOS account statement CSV; backs up existing tos_ytd.csv before overwriting
- `scripts/run_daily_update.py` — orchestrator; delegates to existing import_fills,
  validate_daily_flat, derive_trades, export_trades functions
- `scripts/update_journal_from_export.py` — end-to-end daily entry point: extract →
  backup → import → derive → delete raw export; `--account` defaults to `TOS_PRIMARY`
- `tests/scripts/test_run_daily_update.py` — unit tests for run_daily_update; mocks file I/O
- `tests/scripts/test_extract_trade_history.py` — unit tests for extract_trade_history; real temp files
- `tests/scripts/test_update_journal_from_export.py` — unit tests for wrapper behaviors; mocked sub-steps
- `adapters/broker/tos/import_to_excel.py` — critical bugfix: sort DataFrame by content columns
  before hashing; skip Unnamed: 0 in compute_fill_id; keep row.name (sort-stable position) as
  tiebreaker for same-content fills (partial fills at same second/price)
- `tests/adapters/broker/tos/test_import_to_excel.py` — updated 2 fill_id tests + 1 new test
  for sort-stable position tiebreaker (5 fill_id cases total)

Options limitation (by design):
Derivation uses `stock_only=True` — option fills are imported and stored in fills_clean
but are NOT processed by the FIFO engine. `validate_daily_flat` runs on stock fills only.
Dashboard integration is deferred to Phase A4 (not yet implemented — YAGNI).

Out of scope:
WF phases do not modify domain logic, adapter code, schemas, core_os, or trading invariants.
Dashboard step (A4 not implemented). Options derivation (separate track).
Exception: `adapters/broker/tos/import_to_excel.py` patched as a critical data integrity
bugfix — fill_id hash was positional and rotated on every TOS re-export (newest-first
ordering shifts all row indices), causing all existing fills to be re-imported as duplicates.

Acceptance Criteria:
- [x] `--csv` and `--workbook` flags; exit non-zero with clear message if either path missing
- [x] Backup: copies workbook to `data/output/backups/<stem>_YYYYMMDD_HHMMSS.xlsx` by default;
      `--no-backup` skips; `--backup-dir` overrides destination (default: `data/output/backups/`)
- [x] Import step: calls `import_fills(inplace=True, account="TOS_PRIMARY")`; prints added/skipped counts
- [x] Derive step: reads STOCK-only fills, calls `validate_daily_flat` (fail-closed),
      derives trades, exports, saves workbook in-place
- [x] Exit non-zero on any failure: missing CSV, missing workbook, flat violation
- [x] `update_journal_from_export.py` deletes raw export after successful pipeline completion
- [x] fill_id hash stable across TOS re-exports (sort-stable content order; Unnamed: 0 excluded)
- [x] No domain, core_os, or schema file modified (adapter exception: import_to_excel.py hash fix)
- [x] Career docs updated (case_study_log.md, resume.md, resume_executive.md, client_proposal.md, client_proposal_executive.md)
- [x] `pytest -q` passes

Verification:
- `python scripts/update_journal_from_export.py --raw data/input/raw_export.csv` → prints extract + 3 step headers; deletes raw export; exit 0
- `python scripts/run_daily_update.py --csv data/input/tos_ytd.csv --workbook data/output/journal.xlsx --no-backup` → prints 3 step headers; exit 0
- `python scripts/run_daily_update.py --csv missing.csv --workbook data/output/journal.xlsx` → exit 1, clear error
- Re-running same CSV → Added 0 fills, skipped N duplicates (idempotency confirmed)
- `source .venv/bin/activate && pytest -q` → 199 tests pass

---

# Phase Breakdown – Discretionary Support

---

## Phase A1 – Raw Journal Ingestion (COMPLETE)

Objective:
Build deterministic TOS CSV ingestion before normalization, trade derivation, tagging, or analytics.

Delivered:
- Deterministic TOS CSV parser (`adapters/broker/tos/csv_parser.py`)
- Idempotent Excel append with SHA-256 dedup (`import_to_excel.py`)
- CLI entrypoint (`scripts/journal_import.py`)
- Canonical `Fill` dataclass (`domain/trading/journal/models.py`)
- CI operational
- Domain namespace clarified

Behavior:
- CSV → Raw rows appended to `fills_clean`
- Deduplicated via deterministic `fill_id`
- Canonical columns intentionally unpopulated
- Dashboard formulas preserved but not yet active

Status: Stable in `develop`

---

## Phase A2 – Canonical Fill Mapping (COMPLETE)

Objective:
Deterministically map raw broker columns into canonical `Fill` domain fields.

Scope:
- Explicit field mapping only
- No implicit coercion
- No silent column renaming
- Deterministic normalization
- Populate canonical columns (A–K) in `fills_clean`
- Idempotent (re-running does not overwrite populated values)
- Full test coverage for mapping invariants

Out of Scope:
- FIFO trade derivation
- P/L aggregation
- Tagging
- Reporting

Result after A2:
Canonical fills sheet complete and structurally stable.

---

## Phase A3 – Trade Derivation (FIFO Engine)(COMPLETE)

Objective:
Derive trades deterministically from canonical fills.

Trade Definition:
A trade is a flat-to-flat lifecycle (position 0 → open → 0). Partial closes do not emit a trade until the position returns to flat. Reversals (e.g., long 100, sell 150) close the current lifecycle and open a new one with the excess quantity.

Scope:
- Deterministic FIFO matching
- Position lifecycle tracking
- Trade-level P/L calculation
- Trade sheet generation
- Idempotent trade generation
- Test fixtures for edge cases (partial fills, reversals, etc.)

Shorting Model:
Both long and short positions are supported via directional FIFO queues.
- BUY into no position or an existing long → opens/adds to LONG position (entry lots queued FIFO).
- SELL into no position or an existing short → opens/adds to SHORT position (entry lots queued FIFO).
- SELL into a long position → closes LONG lots in FIFO order (exit). Excess opens a new SHORT.
- BUY into a short position → closes SHORT lots in FIFO order (cover). Excess opens a new LONG.
Only one directional position per symbol exists at any time. Reversals are atomic: close then open.

Fee Handling:
Commissions and fees are pro-rated deterministically when a fill is split across trades.
- Per-unit cost = fill.commission / fill.quantity (Decimal division).
- Allocated cost = per_unit_cost * allocated_quantity.
- Closing fills: pro-rated costs attributed to the closing trade.
- Opening fills (reversal excess): pro-rated costs attributed to the new opening position.
- None commission/fees on a fill are treated as Decimal("0").

Result after A3:
Trade sheet fully populated.
Trade-level P/L correct and reproducible.

---

## Phase A3.1 – Import Pipeline Architectural Cleanup (COMPLETE)

Objective:
Decouple canonical column population from the `--account` flag in `import_to_excel.py`.
The Phase A1/A2 distinction was an incremental development scaffold that leaked into the
production API as a footgun: omitting `--account` silently imports fills that are invisible
to the derive step. This phase removes that ambiguity.

Design invariant:
`import_fills` must always write canonical columns A–K. Parsing a timestamp or quantity
from a raw CSV row has nothing to do with knowing which account a fill belongs to.
`account` is one field (column I) — not a gate on the entire canonical mapping.

Scope:
- `adapters/broker/tos/import_to_excel.py` — remove `if account is not None:` guard;
  always call `_write_canonical_fill`; `account` is a plain string parameter
- `tests/adapters/broker/tos/` — update tests to reflect always-on canonical mapping

Out of Scope:
- No domain model changes
- No schema changes
- No new fields or columns

Acceptance Criteria:
- [x] `import_fills` always populates canonical columns A–K regardless of `account` value
- [x] `account=None` leaves column I empty but does not skip canonical mapping
- [x] Phase A1 raw-only behavior removed from the production call path
- [x] All existing tests updated; `pytest -q` passes

Prerequisite: WF4 merged.
Unblocks: A4 (dashboard requires a correct canonical data pipeline).

---

## Phase A3.2 – Fill-ID Stability Fix (COMPLETE)

Objective:
Fix `compute_fill_id` to use an occurrence counter instead of `row.name` (sort
position) as the duplicate-content tiebreaker. The current approach breaks whenever
a new YTD re-export contains historical fills that sort before existing fills —
all subsequent fill_ids shift, dedup fails, and all existing fills are re-imported,
doubling all P/L figures. Occurrence-based hashing is stable: a fill's id depends
only on its content and how many identical-content fills preceded it in the sorted
DataFrame, not on its absolute position.

Scope:
- `adapters/broker/tos/import_to_excel.py` — `compute_fill_id`, fill_id computation loop in `import_fills`
- `tests/adapters/broker/tos/test_import_to_excel.py` — update 3 tests affected by signature change
- Data recovery: reset journal.xlsx, reimport from tos_ytd.csv, rederive

Out of Scope:
- No changes to canonical mapping, FIFO engine, dashboard, or scripts layer
- No schema changes

Acceptance Criteria:
- [x] `compute_fill_id` uses `occurrence` parameter instead of `row.name`
- [x] Re-importing the same YTD CSV twice produces added=0, skipped=N on second run
- [x] Re-importing a YTD CSV with new historical fills does NOT re-import existing fills
- [x] Two truly identical fills (same content) are both imported (occurrence 0 and 1)
- [x] `pytest -q` passes
- [x] Dashboard 2026-03 monthly P/L correct after recovery (not doubled)

Verification:
```bash
source .venv/bin/activate && pytest -q
# Then manual: check dashboard 2026-03 monthly P/L matches known-good value
```

---

## Phase A4 – Dashboard Activation (COMPLETE)

Objective:
Populate the dashboard tab in journal.xlsx with computed metrics from trades_derived,
written by Python (not Excel formulas) so the dashboard auto-updates every time the
pipeline runs.

Scope:
- Add `write_dashboard(wb, trades)` to `adapters/broker/tos/trade_export.py`
- Call it from `scripts/journal_derive_trades.py` after trades are exported
- Metrics written to dashboard tab (col A = label, col B = value):
  - Total Trades
  - Net P/L (all-time)
  - Win Rate (%)
  - Average R Multiple (N/A placeholder — needs trades_review stop data)
  - Latest Day P/L (most recent trading day, date embedded in label)
  - Monthly P/L (one row per month)
  - Yearly P/L (one row per year)
  - All-Time P/L
  - Biggest Loss Days (top 5 worst days by P/L, with dates)
  - Monthly P/L (excl. top 5 loss days)
- Ensure no mutation of fills_clean or trades_derived sheets
- Dashboard section cleared and rewritten each run (no stale data)

Out of Scope:
- Excel formulas (replaced by Python-written values)
- SQLite analytics layer (A7+)
- Web/plotly dashboard (A7+)
- Average R Multiple computation (requires stop-loss data not yet in pipeline)

Acceptance Criteria:
- [x] `python scripts/journal_derive_trades.py` populates col B of dashboard tab with correct values
- [x] Dashboard clears and rewrites correctly on repeated runs (idempotent)
- [x] fills_clean and trades_derived sheets are not mutated by dashboard write
- [x] pytest -q passes with no regressions
- [x] Win rate and P/L values match manual spot-check against trades_derived data

Verification:
```
source .venv/bin/activate
python scripts/journal_derive_trades.py
# Open data/output/journal.xlsx → dashboard tab → verify col B has values
pytest -q
```

---

## Phase A4.1 – Governance & Dashboard Cleanup (COMPLETE)

Objective:
Bundle four improvements: (1) branch policy change — create feature branches from `develop`
not `integration`; (2) add `/promote_done` command for post-merge finalization steps;
(3) add Latest Day Trade Count row to dashboard for immediate context alongside Latest Day P/L;
(4) check off verified ACs across A3.1, A3.2, and A4 that were deferred to live verification.

Scope:
- `CLAUDE.md` — branching policy section and phase governance checklist
- `.claude/commands/phase_start.md` — Step 3 `git checkout develop`
- `.claude/commands/promote_done.md` — new command file
- `context/project_status.md` — branching policy lines + AC checkboxes + this stub
- `context/templates/PHASE_CHECKLIST.md` — branch from develop
- `context/templates/PHASE_CHAT_KICKOFF_TEMPLATE.md` — branch from develop
- `scripts/scaffold_phase.py` — next-steps git command
- `adapters/broker/tos/trade_export.py` — `write_dashboard()` Latest Day Trades row
- `tests/adapters/broker/tos/test_trade_export.py` — assertion for Latest Day Trades row

Out of Scope:
- No changes to FIFO engine, canonical mapping, or import pipeline
- No new external dependencies
- No schema changes

Acceptance Criteria:
- [x] Feature branch creation instructions updated to `develop` in all 6 locations
- [x] `/promote_done` command exists and prints correct post-merge steps
- [x] Dashboard `Latest Day Trades (<date>)` row appears immediately after `Latest Day P/L` row
- [x] `pytest -q` passes with new test assertion
- [x] A3.1, A3.2, A4 ACs all checked off in project_status.md

Verification:
```bash
source .venv/bin/activate && pytest -q
grep -n "develop" CLAUDE.md .claude/commands/phase_start.md context/templates/PHASE_CHECKLIST.md
```

---

## Phase WF5 – Settings Hook (COMPLETE)

Objective:
Add a PreToolUse hook to `.claude/settings.json` that auto-restores the file before
any `git add` or `git commit`, preventing session-specific Bash permission entries
from being committed.

Scope:
- `.claude/settings.json` — add `hooks.PreToolUse` block; remove 15 session-specific `permissions.allow` entries

Out of Scope:
- No domain, adapter, core_os, or schema changes
- No tests required (WF-track)

Acceptance Criteria:
- [x] `hooks.PreToolUse` block added to `.claude/settings.json` with correct matcher and command
- [x] All session-specific `Bash(...)` entries removed from `permissions.allow`
- [x] `additionalDirectories` preserved
- [x] Hook fires on `git add` and `git commit` and restores the file

Verification:
```bash
# After merge: confirm hook is present
python -c "import json; s=json.load(open('.claude/settings.json')); print(s['hooks'])"
# Manual: add a fake Bash entry, run git add .claude/settings.json — hook should restore it
```

---

## Phase WF6 – Agent SDK Orchestrator (COMPLETE)

Objective:
Deliver the headless phase orchestrator (`scripts/run_phase.py`) that drives the full
phase lifecycle without a human at the keyboard, plus a `/phase_start` spec-capture
enhancement that writes spec content to NOTES.md automatically.

Scope:
- `.claude/commands/phase_start.md` — add step 5b: capture spec content into NOTES.md
- `scripts/run_phase.py` — new file: Agent SDK orchestrator (phase_start → implement → pytest → phase_close)
- `pyproject.toml` — add `claude-agent-sdk` to dev dependencies

Out of Scope:
- No domain, adapter, core_os, or schema changes
- No tests required (WF-track)
- WF7 (`/daily_analysis` command) is a separate phase run via this orchestrator

Acceptance Criteria:
- [x] `phase_start.md` step 5b added: spec content in message or prior context written to NOTES.md
- [x] `scripts/run_phase.py` exists and passes `python -m py_compile scripts/run_phase.py`
- [x] `run_phase.py` uses correct Agent SDK API (AssistantMessage/TextBlock message iteration)
- [x] `pyproject.toml` dev dependencies include `claude-agent-sdk`
- [x] `pytest -q` passes (no regressions)

Verification:
```bash
grep -n "5b" .claude/commands/phase_start.md
python -m py_compile scripts/run_phase.py && echo "OK"
grep "claude-agent-sdk" pyproject.toml
source .venv/bin/activate && pytest -q
```

---

## Phase WF7 – Daily Analysis Command (COMPLETE)

Objective:
Create a `/daily_analysis` command that generates a structured daily trading summary,
prints it to screen, and saves it as both JSON and Markdown artifacts to
`artifacts/trading_analysis/`. Standalone command — not wired to `/daily_update`.

Scope:
- `.claude/commands/daily_analysis.md` — new command (sole deliverable)
- `artifacts/trading_analysis/` — output directory (gitignored via artifacts/)

Out of Scope:
- No domain, adapter, core_os, or schema changes
- No tests required (WF-track)
- `/weekly_review` and `/performance_trends` commands (future phases)

Acceptance Criteria:
- [x] `.claude/commands/daily_analysis.md` exists with all 4 steps implemented
- [x] Command accepts optional `--date YYYY-MM-DD` flag (defaults to today)
- [x] Reads `data/output/journal.xlsx` via pandas; filters by target date
- [x] Computes all required metrics (net P&L, drawdown, run-up, long/short breakdown, oversized positions, opening range, qualitative observations)
- [x] Saves `YYYY-MM-DD.json` and `YYYY-MM-DD.md` to `artifacts/trading_analysis/`
- [x] JSON output matches the specified schema

Verification:
```bash
# Confirm command file exists
ls .claude/commands/daily_analysis.md

# Run against a known trading date
/daily_analysis --date 2026-01-15

# Confirm artifacts saved
ls artifacts/trading_analysis/
```

---

## Phase WF8 – Daily Intelligence Enhancement (COMPLETE)

Objective:
Extend the daily analysis command with discipline tracking and forward-looking action items;
add `/weekly_analysis` and `/morning_report` commands; deliver a backfill script to
populate historical JSON artifacts; and add `--spec-file` to `run_phase.py`.

Scope:
- `.claude/commands/daily_analysis.md` — add `discipline_improved` + `tomorrow_action_items`
- `.claude/commands/weekly_analysis.md` — new command (day-of-week, time-window, direction, profitability)
- `.claude/commands/morning_report.md` — new command (Telegram-ready pre-market brief)
- `scripts/backfill_analysis.py` — new script; quantitative-only JSON backfill for all historical dates
- `scripts/run_phase.py` — add optional `--spec-file <path>` argument

Out of Scope:
- No domain, adapter, core_os, or schema changes
- No new tests required (WF-track)
- Broker API or live data fetch

Acceptance Criteria:
- [ ] `.claude/commands/daily_analysis.md` outputs `discipline_improved` (Yes/No/N/A) and `tomorrow_action_items` in JSON and printed summary
- [ ] `.claude/commands/weekly_analysis.md` reads all daily JSONs, computes day-of-week + time-window + direction + profitability metrics; on Fridays adds Week Wrap section
- [ ] `.claude/commands/morning_report.md` generates Telegram-ready plain text brief, saves to `artifacts/morning_reports/YYYY-MM-DD.txt`
- [ ] `scripts/backfill_analysis.py` backfills quantitative JSON artifacts for all historical dates, prints summary
- [ ] `scripts/run_phase.py` accepts optional `--spec-file <path>` argument, writes to NOTES.md, backward compatible
- [ ] `python scripts/backfill_analysis.py` runs successfully on the feature branch
- [x] `pytest -q` passes (WF-track, no new tests required)

Verification:
```bash
# Confirm command files exist
ls .claude/commands/daily_analysis.md .claude/commands/weekly_analysis.md .claude/commands/morning_report.md
# Confirm backfill script runs
source .venv/bin/activate && python scripts/backfill_analysis.py
# Confirm run_phase.py accepts --spec-file
python scripts/run_phase.py --help | grep spec-file
# Tests pass
source .venv/bin/activate && pytest -q
```

---

## Phase WF9 – Monthly Analysis Command (COMPLETE)

Objective:
Add `/monthly_analysis` command to complete the daily→weekly→monthly intelligence hierarchy.
Monthly P&L tracking is the primary unit for measuring progress toward steady income.

Scope:
- `.claude/commands/monthly_analysis.md` — new command (primary deliverable)
- `.claude/commands/daily_analysis.md` — add `or_total_loss` field to `opening_range` artifact block
- `artifacts/monthly_analysis/` — output directory (gitignored via artifacts/)

Out of Scope:
- No domain, adapter, core_os, or schema changes
- No new tests required (WF-track)

Acceptance Criteria:
- [x] `/monthly_analysis` command file exists at `.claude/commands/monthly_analysis.md`
- [x] `/monthly_analysis --month 2026-03` produces correct output for March 2026
- [x] Outlier-capped P&L computed correctly (loss days floored at -$250)
- [x] Week-by-week breakdown shows correct ISO week groupings
- [x] Prior month comparison renders when prior artifact exists; "(no prior month data)" when not
- [x] `artifacts/monthly_analysis/2026-03.md` saved
- [x] OR total loss section in monthly output — Option B fallback for old artifacts, Option A (`or_total_loss` in `opening_range`) for new `/daily_analysis` runs going forward
- [x] `daily_analysis.md` updated to write `or_total_loss` to artifact
- [ ] `/monthly_analysis` (no args) runs correctly for current month (verify at runtime)
- [x] Career docs updated (5 files)
- [x] Phase marked COMPLETE in `context/project_status.md`

Verification:
```bash
# Confirm command files exist
ls .claude/commands/monthly_analysis.md
ls .claude/commands/daily_analysis.md

# Run against current month
/monthly_analysis

# Run against specific month
/monthly_analysis --month 2026-03

# Confirm artifact saved
ls artifacts/monthly_analysis/
```

---

## Phase WF11 – WF Cleanup Bundle (COMPLETE)

Objective:
Ship three small WF-track improvements: rewrite `/daily_update` slash command to use
`run_daily_update.py` (Schwab auto-path + CSV fallback), add per-step timestamps to
`run_phase.py`, and update project_status.md backlog.

Scope:
- `.claude/commands/daily_update.md` — rewrite to call `run_daily_update.py`
- `scripts/run_phase.py` — per-step timestamps (start time + elapsed per stage)
- `context/project_status.md` — JSON sidecar backlog items; WF11→WF12 launchd renumber

Out of Scope:
- No changes to `domain/`, `adapters/`, `core_os/`, `schemas/` (WF-track invariant)
- No new tests required

Acceptance Criteria:
- [x] `/daily_update` with `SCHWAB_CLIENT_ID` set calls `run_daily_update.py` (no CSV)
- [x] `/daily_update` with `SCHWAB_CLIENT_ID` unset + CSV present calls `run_daily_update.py --csv`
- [x] `/daily_update` unset + no CSV stops with clear error + remediation steps
- [x] `run_phase.py` logs `=== <stage> === [started HH:MM:SS]` and `=== <stage> DONE === [elapsed Xm Ys]`
- [x] `project_status.md` backlog includes weekly and monthly JSON sidecar items
- [x] `project_status.md` renames WF11 launchd → WF12; WF11 heading added for this phase
- [x] pytest -q passes (251 tests)
- [x] Career docs updated (5 files)
- [x] Phase marked COMPLETE

---

## Phase WF13 – Full Daily Pipeline Automation (COMPLETE)

Objective:
Replace the single `run_daily_update.py` launchd call with a full post-market pipeline
script (`run_daily_pipeline.py`) that sequences: daily_update → /daily_analysis (Agent SDK,
with LLM observations) → /weekly_analysis (Agent SDK) → /morning_report for tomorrow →
Telegram delivery of both analysis reports. Schedule changed from 17:30 to 13:15 PST.

Scope: WF-track only. No changes to `domain/`, `adapters/`, `core_os/`, or `schemas/`.

Acceptance Criteria:
- [x] `scripts/run_daily_pipeline.py` created; all 6 steps execute in sequence
- [x] Exit 1 if `run_daily_update.py` fails; exits 0 gracefully if no Telegram creds
- [x] Plist template updated: calls `run_daily_pipeline.py` at 13:15 PST weekdays
- [ ] `python scripts/install_launchd.py` reinstalls; `launchctl list | grep agentos` shows both
- [ ] Manual test: `launchctl start com.raheem.agentos.daily_update` triggers full pipeline
- [ ] Telegram receives daily_analysis and weekly_analysis reports
- [ ] `artifacts/morning_reports/TOMORROW.txt` written by pipeline
- [x] All existing tests pass (no logic changes to core pipeline)
- [x] Career docs updated (5 files)
- [x] Phase marked COMPLETE in `context/project_status.md`

---

## Phase WF14 – Monthly P&L Table (COMPLETE)

Objective:
Add an "All-Time Monthly P&L" section to the `/monthly_analysis` command output,
showing net P&L for every month in the journal. Appears in screen output, saved `.md`
artifact, and Telegram delivery.

Scope:
- `.claude/commands/monthly_analysis.md` — WF-track only

Out of Scope:
- `domain/`, `adapters/`, `core_os/`, `schemas/`, `scripts/` — no changes

Acceptance Criteria:
- [x] "All-Time Monthly P&L" section appears in `/monthly_analysis` output
- [x] Values calculated from `trades_derived` grouped by month (same as dashboard)
- [x] Current month row has `←` marker
- [x] Section included in saved `artifacts/monthly_analysis/2026-04.md`
- [x] Section omitted gracefully if data unavailable (no crash)
- [x] All existing tests pass
- [x] Career docs updated (5 files)
- [x] Phase marked COMPLETE in `context/project_status.md`

Verification:
```bash
pytest -v
# Run /monthly_analysis and verify "All-Time Monthly P&L" table appears
```

---

## Phase WF15 – Morning Report Weekend Skip Fix (COMPLETE)

Objective:
Fix the Monday morning report gap. Friday's pipeline used `today + 1 day` as the
next-day date, generating a Saturday filename that the 06:15 send job never finds
on Monday. Fix: when pipeline runs on Friday (weekday=4), add 3 days instead of 1
to land on Monday.

Scope:
- `scripts/run_daily_pipeline.py` — next-day date calculation (WF-track)

Out of Scope:
- No changes to `domain/`, `adapters/`, `core_os/`, or `schemas/`

Acceptance Criteria:
- [x] Friday pipeline generates `artifacts/morning_reports/YYYY-MM-DD.txt` with Monday's date
- [x] All other weekdays still use `today + 1`
- [x] Career docs updated (5 files)
- [x] Phase marked COMPLETE in `context/project_status.md`

Verification:
```bash
python -c "import datetime; d = datetime.date(2026, 4, 10); print(d + datetime.timedelta(days=3 if d.weekday()==4 else 1))"
# Expected: 2026-04-13
```

---

## Phase WF16 – Session Forensic Command (COMPLETE)

Objective:
Deliver a deep post-session analysis command (`/session_forensic`) that goes beyond
`/daily_analysis`. Where daily analysis answers "what happened", the forensic answers
"exactly when did it go wrong, why, and what would different rules have produced."
Auto-delivered to Telegram on significant days (|P&L| ≥ $200); available on-demand
for any date.

Scope:
- `.claude/commands/session_forensic.md` — slash command
- `scripts/session_forensic.py` — computation script (command + pipeline)
- `scripts/run_daily_pipeline.py` — conditional Telegram delivery

Out of Scope:
- No changes to `domain/`, `adapters/`, `core_os/`, `schemas/` (WF-track invariant)

Acceptance Criteria:
- [x] `/session_forensic` runs for any date with trades in journal
- [x] Intraday timeline shows peak, session low, and -$300 crossing (if applicable)
- [x] Hourly breakdown covers all hours with trades
- [x] Direction split verdict generated correctly
- [x] Worst 5 trades ranked correctly; oversized annotated with `*` footnote
- [x] All 4 rule simulations computed correctly
- [x] Quality filter simulation shown when A6 tags available; omitted when not
- [x] Tag summary shown when A6 tags populated; omitted gracefully when empty
- [x] Claude observations generated (2-3 sentences, ≤ 60 chars/line)
- [x] Artifact saved to `artifacts/session_forensic/YYYY-MM-DD.md`
- [x] Pipeline auto-sends forensic to Telegram when `abs(net_pnl) >= 200`
- [x] No trades for date → graceful fail-open message, no crash
- [x] WF-track only: no changes to `domain/`, `adapters/`, `core_os/`, `schemas/`
- [x] Career docs updated (5 files)
- [x] Phase marked COMPLETE in `context/project_status.md`

Verification:
```bash
python scripts/session_forensic.py --date 2026-04-14
ls artifacts/session_forensic/2026-04-14.md
pytest -q
```

---

## Phase WF12 – launchd + Telegram Bot (COMPLETE)

Objective:
Three WF-track deliverables bundled: (1) macOS launchd job to run `run_daily_update.py`
nightly after market close, (2) Telegram morning report delivery via a second launchd
job at 06:15 PST, and (3) MEMORY.md injection into `run_phase.py` so autonomous Agent
SDK sessions respect persistent memory rules.

Scope:
- `config/launchd/com.raheem.agentos.daily_update.plist.template` — new
- `config/launchd/com.raheem.agentos.morning_report.plist.template` — new
- `scripts/install_launchd.py` — new setup script
- `scripts/send_morning_report.py` — new Telegram delivery script
- `scripts/run_phase.py` — inject MEMORY.md into system prompt
- `.env.template` — document TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID

Out of Scope:
- No changes to `domain/`, `adapters/`, `core_os/`, `schemas/` (WF-track invariant)
- Two-way Telegram bot / command handling (future phase)
- Telegram delivery of `/daily_reminder` or `/daily_analysis` (WF13)

Acceptance Criteria:
- [x] `config/launchd/com.raheem.agentos.daily_update.plist.template` created
- [x] `config/launchd/com.raheem.agentos.morning_report.plist.template` created
- [x] `scripts/install_launchd.py` created — resolves template vars, installs both plists
- [x] `scripts/send_morning_report.py` created — reads today's .txt, sends to Telegram
- [x] `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` documented in `.env.template`
- [x] `scripts/run_phase.py` modified — MEMORY.md loaded and appended to system_prompt
- [x] `run_phase.py` prints `[memory] Loaded N chars` or `[memory] MEMORY.md not found` on each run
- [x] MEMORY.md path encoding verified to match actual ~/.claude/projects/ directory name
- [x] All existing tests pass (no logic changes to core pipeline)
- [x] No secrets committed (.env never touched, only .env.template)
- [x] Career docs updated (5 files)
- [x] Phase marked COMPLETE in `context/project_status.md`

Verification:
```bash
# Confirm new files exist
ls config/launchd/
ls scripts/install_launchd.py scripts/send_morning_report.py

# Verify MEMORY.md path encoding
python -c "
from pathlib import Path
REPO = Path('/Users/raheem/Documents/business/ai/agentos/core-agent-os')
encoded = str(REPO).replace('/', '-').lstrip('-')
p = Path.home() / f'.claude/projects/{encoded}/memory/MEMORY.md'
print(p.exists(), p)
"

# Tests pass
source .venv/bin/activate && pytest -q

# Check .env.template for Telegram keys
grep TELEGRAM .env.template
```

---

## Phase WF10 – Daily Reminder Command (COMPLETE)

Objective:
Add `/daily_reminder` command — pre-session behavioral coaching that synthesizes recurring
lessons across the last N sessions into standing rules with violation-rate evidence.

Scope:
- `.claude/commands/daily_reminder.md` — new command (sole deliverable)
- `artifacts/daily_reminders/` — output directory (gitignored via artifacts/)

Out of Scope:
- No domain, adapter, core_os, or schema changes
- No new tests required (WF-track)

Acceptance Criteria:
- [ ] `.claude/commands/daily_reminder.md` created with all 4 steps
- [ ] `--date` and `--sessions` flags handled; defaults to today/10
- [ ] Python loader outputs JSON with all required fields; runs via Bash tool
- [ ] Output has all 5 sections in order
- [ ] Chasing definition and 3 standing rules hardcoded verbatim in Step 3
- [ ] Pattern alerts use CRITICAL/WARNING/OK tiers with concrete examples
- [ ] All lines ≤60 chars; plain text; no markdown; ALL CAPS headers
- [ ] Saves to `artifacts/daily_reminders/TARGET_DATE.txt`
- [x] Career docs updated (5 files)
- [ ] Phase marked COMPLETE in `context/project_status.md`

Verification:
```bash
# Confirm command file exists
ls .claude/commands/daily_reminder.md

# Run with defaults
/daily_reminder

# Run with specific date and session count
/daily_reminder --date 2026-03-31 --sessions 10

# Confirm artifact saved
ls artifacts/daily_reminders/
```

---

## Phase WF17 – Real-Time Setup Alerting (IN PROGRESS)

Objective:
Replace the manual TOS chart → ChatGPT → trade workflow with a real-time polling daemon
(`scripts/setup_detector.py`) that detects VWAP acceptance/rejection, range breakout, and
VWAP reclaim patterns every 60 seconds during market hours and sends formatted Telegram
alerts with A7 edge data and a TRADE / NO-TRADE recommendation.
Also wire bar fetch + re-derive steps into `run_daily_pipeline.py` so tag columns are
always fully populated after each daily pipeline run.

Scope:
- `scripts/setup_detector.py` — real-time polling daemon (new)
- `tests/scripts/test_setup_detector.py` — unit tests, no live API calls (new)
- `config/launchd/com.raheem.agentos.setup_detector.plist.template` — launchd template (new)
- `scripts/run_daily_pipeline.py` — add steps 1.5 (bar fetch) and 1.6 (re-derive)

Out of Scope:
- No changes to `domain/`, `adapters/`, `core_os/`, or `schemas/`
- No changes to existing slash commands other than `run_daily_pipeline.py`

Acceptance Criteria:
- [x] `pytest tests/scripts/test_setup_detector.py` — all test classes pass
- [x] `pytest -q` — full suite passes (357+ tests)
- [ ] `python scripts/setup_detector.py --symbol TSLA --dry-run` runs without error (requires market hours 6:25–13:05 PST weekdays)
- [x] Kill switch stops the daemon (exit code 1)
- [x] `run_daily_pipeline.py` has bar fetch (step 1.5) + re-derive (step 1.6) wired in
- [ ] Live/dry-run alerts match Telegram format spec (requires live market hours test)
- [x] Career docs updated (all 5 files)
- [ ] Phase WF17 marked COMPLETE in `context/project_status.md`

Verification:
```bash
pytest tests/scripts/test_setup_detector.py -v
pytest -q
python scripts/setup_detector.py --symbol TSLA --dry-run
```

---

## Phase WF17-HF2 – Setup Detector Caffeinate Fix (COMPLETE)

Objective:
Prevent Mac idle sleep from interrupting the setup_detector poll loop. `time.sleep(60)`
pauses when the Mac sleeps, causing 20–70 minute polling gaps and missed setup alerts.
Wrap the daemon with `caffeinate -i` in the launchd plist so the Mac stays awake during
market hours (6:25–13:05 Pacific) while the daemon is running.

Scope:
- `config/launchd/com.raheem.agentos.setup_detector.plist.template` — add `caffeinate -i` before Python in ProgramArguments

Out of Scope:
- No changes to `domain/`, `adapters/`, `core_os/`, or `schemas/`
- No test changes

Acceptance Criteria:
- [x] Plist template wraps Python with `/usr/bin/caffeinate -i`
- [x] Live installed plist updated and reloaded
- [x] Career docs updated (all 5 files)
- [x] Hotfix marked COMPLETE

---

## Phase WF18 – Failed Breakout Detection (COMPLETE)

Objective:
Detect breakout traps in real-time: when a range_breakout alert fires and price
subsequently reverses back through the breakout level, fire a failed_breakout alert
in the opposite direction. Pattern the user actively trades (confirmed April 17, 2026).

Scope:
- `scripts/setup_detector.py` — add `detect_failed_breakout()`; wire into `detect_setups()`; add `failed_breakout` to `format_alert()` pattern labels
- `tests/scripts/test_setup_detector.py` — `TestDetectFailedBreakout` class (6 tests)
- `context/project_status.md` — WF18 phase section + backlog entry
- All 5 career docs

Out of Scope:
- No changes to `domain/`, `adapters/`, `core_os/`, or `schemas/`
- No launchd changes

Acceptance Criteria:
- [x] `detect_failed_breakout()` fires SHORT alert when LONG breakout reverses through level
- [x] `detect_failed_breakout()` fires LONG alert when SHORT breakout reverses through level
- [x] No alert fires without a prior `range_breakout` in `recent_alerts`
- [x] Failed breakout dedup key distinct from `range_breakout` key
- [x] `pytest tests/scripts/test_setup_detector.py` passes (including new `TestDetectFailedBreakout`)
- [x] `pytest -q` passes (full suite — 390 pass, 7 pre-existing failures in unrelated test_run_daily_update.py)
- [x] Career docs updated (all 5 files)
- [x] Phase marked COMPLETE

Verification:
```bash
pytest tests/scripts/test_setup_detector.py -v
pytest -q
```

---

## Phase WF19 – Schwab OAuth Token Keepalive & Failure Alerting (COMPLETE)

Objective:
Add proactive keepalive and immediate Telegram alerting for Schwab OAuth failures.
A daily keepalive script rotates the refresh token each trading day to prevent silent
7-day expiry. All three OAuth callers (keepalive, schwab_fetch_fills, setup_detector)
send a Telegram alert when OAuthError occurs so the user knows to re-authenticate
without checking logs manually.

Scope:
- `scripts/schwab_token_keepalive.py` — new standalone keepalive; rotates token daily; Telegrams on OAuthError
- `scripts/run_daily_pipeline.py` — add step 0 (fail-open keepalive subprocess)
- `scripts/schwab_fetch_fills.py` — add `_send_telegram_alert()`; call on OAuthError before sys.exit(1)
- `scripts/setup_detector.py` — add `OAuthError` import; `_oauth_alert_sent` flag; split OAuthError from generic except in `fetch_latest_bars()`
- `tests/scripts/test_schwab_token_keepalive.py` — new, 3 tests
- `tests/scripts/test_setup_detector.py` — add `TestOAuthAlertBehavior` (3 tests)
- `tests/scripts/test_schwab_fetch_fills.py` — new, 2 tests
- `context/project_status.md` — WF19 phase section + backlog entry
- All 5 career docs

Out of Scope:
- No changes to `domain/`, `adapters/`, `core_os/`, or `schemas/`
- No launchd changes

Acceptance Criteria:
- [x] `schwab_token_keepalive.py` exits 0 on success; sends Telegram and exits 1 on OAuthError
- [x] `run_daily_pipeline.py` calls keepalive as step 0 (fail-open; pipeline continues on failure)
- [x] `schwab_fetch_fills.py` sends Telegram alert before sys.exit(1) on OAuthError
- [x] `setup_detector.fetch_latest_bars()` catches OAuthError separately; sends Telegram once per daemon lifetime; returns []
- [x] Generic exceptions in `fetch_latest_bars()` do NOT trigger Telegram alert
- [x] `pytest tests/scripts/test_schwab_token_keepalive.py -v` passes (3 tests)
- [x] `pytest tests/scripts/test_setup_detector.py::TestOAuthAlertBehavior -v` passes (3 tests)
- [x] `pytest tests/scripts/test_schwab_fetch_fills.py -v` passes (2 tests)
- [x] `pytest -q` passes (full suite, 405 passed)
- [x] Career docs updated (all 5 files)
- [x] Phase marked COMPLETE

Verification:
```bash
pytest tests/scripts/test_schwab_token_keepalive.py -v
pytest tests/scripts/test_setup_detector.py::TestOAuthAlertBehavior -v
pytest tests/scripts/test_schwab_fetch_fills.py -v
pytest -q
```

---

## Phase WF20 – Journal Backup via rsync (COMPLETE)

Objective:
Add a launchd job on MacBook that rsyncs `data/` from Mac Mini to MacBook daily
at 1:30 PM PST (after the 1:15 PM pipeline run), keeping the MacBook as a live
backup of the canonical journal.

Scope:
- `scripts/journal_backup.py` — new rsync wrapper with Telegram alerting
- `config/launchd/com.raheem.agentos.journal_backup.plist.template` — new
- `context/project_status.md` — this section + COMPLETE
- All 5 career docs

Out of Scope:
- No changes to `domain/`, `adapters/`, `core_os/`, or `schemas/` (WF-track)

Acceptance Criteria:
- [x] `config/launchd/com.raheem.agentos.journal_backup.plist.template` exists with `__VENV_PYTHON__` and `__REPO_ROOT__` placeholders; Mac Mini connection via `.env`
- [x] Schedule is 1:30 PM (Hour=13, Minute=30) Mon–Fri
- [x] rsync syncs `data/` directory (no `--delete` flag)
- [x] Log paths use `__REPO_ROOT__/artifacts/logs/journal_backup_launchd.log`
- [x] `pytest -q` passes (no regressions)
- [x] Career docs updated (all 5 files)
- [x] Phase marked COMPLETE in `context/project_status.md`

Verification:
```bash
pytest -q
# Inspect plist template for correct placeholders, schedule, rsync flags
cat config/launchd/com.raheem.agentos.journal_backup.plist.template
```

---

## Phase WF21 – API Key Auth for Pipeline (COMPLETE)

Objective:
Switch Agent SDK calls in `run_daily_pipeline.py` and `run_phase.py` to authenticate via
`ANTHROPIC_API_KEY` instead of the Claude Code interactive session. Eliminates pipeline
failures caused by Claude Code session expiry on Mac Mini (happened 2026-04-22).

Scope:
- `scripts/run_daily_pipeline.py` — add `env={"ANTHROPIC_API_KEY": api_key}` to `ClaudeAgentOptions`
- `scripts/run_phase.py` — same fix
- `.env.template` — document `ANTHROPIC_API_KEY` as required for headless pipeline
- `context/project_status.md` — WF21 stub + backlog correction (WF21 → WF22 for Alert Journal)
- All 5 career docs

Out of Scope:
- No changes to `domain/`, `adapters/`, `core_os/`, or `schemas/` (WF-track invariant)
- No new tests required (WF-track)

Acceptance Criteria:
- [x] `ClaudeAgentOptions` in `run_daily_pipeline.py` passes `ANTHROPIC_API_KEY` via `env=`
- [x] `ClaudeAgentOptions` in `run_phase.py` passes `ANTHROPIC_API_KEY` via `env=`
- [x] Warning logged if `ANTHROPIC_API_KEY` not set (fail-open — pipeline still runs)
- [x] `.env.template` documents `ANTHROPIC_API_KEY`
- [x] `pytest -q` passes
- [x] Career docs updated (all 5 files)
- [x] Phase marked COMPLETE in `context/project_status.md`

Verification:
```bash
grep -n "ANTHROPIC_API_KEY" scripts/run_daily_pipeline.py
grep -n "ANTHROPIC_API_KEY" scripts/run_phase.py
pytest -q
```

---

## Phase WF22 – Alert Journal (COMPLETE)

Objective:
Persist every setup_detector alert to SQLite (`alerts` table in `bars.db`), then
add a companion script (`replay_alerts.py`) that replays a day's alerts against
stored bar data to compute hypothetical P&L. Wire replay into `run_daily_pipeline.py`
with Telegram delivery. Answers: "how many setups fired today?" and "what was the
hypothetical outcome?"

Scope:
- `core_os/db/models.py` — add `Alert` ORM model
- `scripts/setup_detector.py` — persist each fired alert to SQLite (fail-open)
- `scripts/replay_alerts.py` — replay alerts against bars; save artifact + print P&L table
- `scripts/run_daily_pipeline.py` — add step 2c: run replay_alerts, send report to Telegram
- `tests/core_os/db/test_alert_model.py` — ORM model insert/query round-trip
- `tests/scripts/test_setup_detector.py` — add `TestAlertPersistence` class
- `tests/scripts/test_replay_alerts.py` — unit tests for replay logic
- `context/project_status.md` — WF22 phase section + System Architecture section + COMPLETE
- All 5 career docs

Out of Scope:
- No changes to `domain/`, `adapters/`, `core_os/schemas/`, or `core_os/audit/` (WF-track invariant)
- Actual vs. alert comparison (did you trade?) deferred to A11 (requires journal in SQLite)

Acceptance Criteria:
- [x] `Alert` ORM model added to `core_os/db/models.py`; `alerts` table auto-created at startup
- [x] `setup_detector.py` persists every fired alert (TRADE/NO-TRADE/UNCERTAIN, dry_run=1 included); fail-open
- [x] `replay_alerts.py` runs standalone; saves to `artifacts/alert_replay/YYYY-MM-DD.md`; prints P&L table
- [x] `run_daily_pipeline.py` runs `replay_alerts.py` as step 2c; sends to Telegram if alerts exist
- [x] `System Architecture` section added to `context/project_status.md`
- [x] All new tests pass; `pytest -q` passes with no regressions
- [x] Career docs updated (all 5 files)
- [x] Phase marked COMPLETE in `context/project_status.md`

Verification:
```bash
pytest tests/core_os/db/test_alert_model.py -v
pytest tests/scripts/test_setup_detector.py::TestAlertPersistence -v
pytest tests/scripts/test_replay_alerts.py -v
pytest -q
python scripts/replay_alerts.py --date $(date +%Y-%m-%d) --symbol TSLA
```

---

## Phase WF22-HF1 – Fix test_run_daily_update OAuth mock gap (COMPLETE)

Objective:
7 tests in `tests/scripts/test_run_daily_update.py` were failing because
`SCHWAB_CLIENT_ID` is set in the environment on Mac Mini, causing `run_daily_update`
to invoke the real Schwab API instead of the mocked CSV path. Fix: patch
`os.getenv` to return `None` in each affected test so `use_schwab` is always
`False` regardless of environment.

Scope:
- `tests/scripts/test_run_daily_update.py` — add `os.getenv` mock to 7 failing tests

Out of Scope:
- No production code changes

Acceptance Criteria:
- [x] All 7 previously failing tests now pass
- [x] Full suite passes (`pytest -q` → 434 passed)

---

## Phase WF23 – Autonomous Scheduler (COMPLETE)

Objective:
Enable Mac Mini to initiate full phase cycles autonomously — a launchd job fires
`run_phase.py` on a schedule, a backlog reader picks the next phase from
`context/project_status.md`, and the agent implements + pushes a PR without any
MacBook involvement. Human only reviews and merges on GitHub.

Scope:
- `scripts/backlog_reader.py` — pure-function parser; `get_next_pending_phase()` returns `(phase_id, slug)` or `None`; CLI with `--json` flag
- `scripts/run_autonomous_scheduler.py` — kill-switch-first orchestrator; reads backlog, launches `run_phase.py --auto-pr`
- `scripts/run_phase.py` — `--auto-pr` flag + `_auto_gh_pr_create()` helper (reads `pr_draft.md` + `pr_title.txt`, fires `gh pr create`)
- `config/launchd/com.raheem.agentos.autonomous_scheduler.plist.template` — weekday 08:00 schedule, `PYTHONUNBUFFERED=1`
- `tests/scripts/test_backlog_reader.py` — 14 tests (slugify × 5, get_next_pending_phase × 9)
- `tests/scripts/test_run_autonomous_scheduler.py` — 5 tests (kill switch × 3, dry-run × 2)

Out of Scope:
- No changes to `domain/`, `adapters/`, `core_os/`, or `schemas/`
- launchd installation (manual step using existing `install_launchd.py` pattern)
- Inter-phase parallelism via `git worktree` (future enhancement)

Acceptance Criteria:
- [x] Backlog reader: reads `context/project_status.md`, returns next pending phase ID + slug
- [x] launchd plist template for autonomous scheduler (configurable schedule)
- [x] `run_phase.py` extended (or new script) to support backlog-driven invocation
- [x] `gh pr create` fires automatically inside the agent session (no manual step)
- [x] Kill switch (`config/STOP_TRADING`) also blocks autonomous scheduler from starting
- [x] Career docs updated (all 5 files)

Verification:
```bash
# Backlog reader
python scripts/backlog_reader.py                        # prints next pending phase
python scripts/backlog_reader.py --json                 # JSON output

# Dry-run (no phase started)
python scripts/run_autonomous_scheduler.py --dry-run

# Kill switch blocks startup
touch config/STOP_TRADING && python scripts/run_autonomous_scheduler.py; rm config/STOP_TRADING

# Tests
pytest tests/scripts/test_backlog_reader.py tests/scripts/test_run_autonomous_scheduler.py -v
```

---

## Phase WF24 – Setup Detector Logging Timestamps (COMPLETE)

Objective:
Add timestamps to every log line in `scripts/setup_detector.py` so errors
in `.error` log files can be correlated to specific bar times. Currently all
`print()` calls lack timestamps, making it impossible to know when an OAuth
failure or bar fetch error occurred during the session.

Scope:
- `scripts/setup_detector.py` — add `_log()` helper; replace all bare `print()` calls
- `tests/scripts/test_setup_detector.py` — add `TestLogTimestamp` class (3 tests)

Out of Scope:
- No changes to `domain/`, `adapters/`, `core_os/`, or `schemas/` (WF-track invariant)

Acceptance Criteria:
- [x] All `print()` calls in `setup_detector.py` replaced with `_log()`
- [x] Every log line includes `HH:MM:SS` timestamp
- [x] Error lines go to stderr; info lines go to stdout
- [x] poll log line no longer duplicates timestamp in the message body
- [x] `TestLogTimestamp` (3 tests) pass
- [x] Full pytest suite passes
- [x] Career docs updated (all 5 files)
- [x] Phase marked COMPLETE in `context/project_status.md`

Verification:
```bash
pytest tests/scripts/test_setup_detector.py::TestLogTimestamp -v
pytest -q
```

---

## Phase WF29 – Journal Integrity Check (COMPLETE)

Objective:
Daily automated verification that bars.db matches journal.xlsx during the A11 dual-write
transition period. Sends a Telegram report with fill count, trade count, manual field,
pipeline error, and P&L delta checks.

Scope:
- `scripts/journal_integrity_check.py` — new; 5 checks + Telegram report + --date/--journal/--no-telegram flags
- `config/launchd/com.raheem.agentos.journal_integrity_check.plist.template` — new; fires 1:45 PM PST Mon–Fri

Acceptance Criteria:
- [x] `scripts/journal_integrity_check.py` exists; performs all 5 checks
- [x] Telegram report sent on success and on any flagged issue
- [x] Fail-open Telegram (script never raises on Telegram failure)
- [x] `--date` flag accepted; defaults to today
- [x] `config/launchd/com.raheem.agentos.journal_integrity_check.plist.template` exists
- [x] Schedule is 1:45 PM (Hour=13, Minute=45) Mon–Fri
- [x] `pytest -q` passes
- [x] Career docs updated (all 5 files)
- [x] Phase marked COMPLETE in `context/project_status.md`
- [x] Backlog updated: A8–A11 struck, A12 marked next

---

## Phase WF28 – session_forensic Tag Column & vwap_at_entry Guards (COMPLETE)

Objective:
Guard `session_forensic.py` against crashes when A6 tag columns or `vwap_at_entry`
are absent from the trades DataFrame, enabling the command to run on untagged session days.

Scope:
- `scripts/session_forensic.py` — add `_REQUIRED_TAG_COLS` early-return guard at top of `_tag_summary()`; refactor `vwap_at_entry` inline conditional into explicit if/else branches with `pd.Series(False)` fallbacks

Out of Scope:
- Changes to any other script or MCP tool
- New tests (guard paths are defensive; existing test suite covers no regression)

Acceptance Criteria:
- [x] `_tag_summary()` returns `None` early when any required A6 tag column is absent from the DataFrame
- [x] `vwap_at_entry` column absent → `vwap_pos` and `range_mask` default to `pd.Series(False)` without raising `KeyError`
- [x] `/session_forensic` runs without crash on days that have trades but no A6 tags

Verification:
```bash
pytest -q
python scripts/session_forensic.py --date 2026-04-30
```

---

## Phase WF30 – Alert Outcome Feedback Loop (COMPLETE)

Objective:
Close the feedback loop between `replay_alerts.py` outcomes and the A7 edge engine so
`setup_detector` can produce `TRADE` signals based on historical alert performance per
`pattern_type + direction`, unblocking A12 automated trading.

Scope:
- `core_os/db/models.py` — add 4 nullable outcome columns to `Alert` model
- `alembic/versions/<hash>_add_alert_outcome_columns.py` — new Alembic migration
- `scripts/replay_alerts.py` — persist outcomes to DB; add `--backfill` flag
- `scripts/compute_edge_table.py` — add `compute_pattern_edge()`; save `pattern_edge.json`
- `scripts/setup_detector.py` — load `pattern_edge.json`; check pattern edge before tag edge
- `tests/scripts/test_replay_alerts.py` — outcome persistence + backfill tests
- `tests/scripts/test_compute_pattern_edge.py` — new: edge computation + threshold logic

Out of Scope:
- Changes to `domain/`, `adapters/`, or `schemas/`
- Unrealized P&L or live quote integration
- A12 automation logic itself

Acceptance Criteria:
- [x] `Alert` model has `replay_outcome`, `replay_pnl_per_share`, `replay_pnl_dollar`, `replay_exit_price` columns (nullable)
- [x] Alembic migration adds the 4 columns; existing rows unaffected
- [x] `replay_alerts.py` persists outcomes to DB after computing; idempotent on re-run
- [x] `--backfill` flag loops all dates with alerts >= `--since` date and persists outcomes
- [x] `compute_pattern_edge()` reads from alerts with outcomes; groups by `pattern_type + direction`; applies MIN_PATTERN_SAMPLE=15 guard; outputs `pattern_edge.json`
- [x] `compute_edge_table.py` main() calls `compute_pattern_edge()` after existing edge table computation
- [x] `setup_detector` loads `pattern_edge.json` at startup (fail-open if file missing)
- [x] `setup_detector` checks pattern edge first, falls back to tag edge, falls back to UNCERTAIN
- [x] `pytest -q` passes
- [x] Career docs updated (5 files)
- [x] `context/project_status.md` WF30 marked COMPLETE

Verification:
```bash
source .venv/bin/activate && pytest -q
python scripts/compute_edge_table.py  # generates pattern_edge.json
# Post-merge on Mac Mini:
python scripts/replay_alerts.py --backfill --since 2026-01-01
python scripts/compute_edge_table.py
```

---

## Phase WF31 – Level Detection Engine (COMPLETE)

Objective:
Algorithmically identify key price zones from bar data (PDH/PDL/PDC, swing points,
multi-touch zones, VWAP, round numbers), score by significance, flag chop zones, and
persist to `levels` + `market_state_signals` tables in bars.db. Adds Gate 2 (level
proximity check) to `setup_detector` and suppresses UNCERTAIN Telegram alerts so every
Telegram = actionable TRADE.

Scope:
- `scripts/compute_levels.py` — new; eod + premarket modes; reads bars.db, writes levels + market_state_signals, sends basic Telegram
- `scripts/setup_detector.py` — add Gate 2 (level proximity + significance >= 2); Gate 1 refinement (INSUFFICIENT_DATA vs NEGATIVE_EDGE); UNCERTAIN Telegram suppression
- `alembic/versions/b2c3d4e5f6a7_add_levels_tables.py` — new migration (levels + market_state_signals tables)
- `core_os/db/models.py` — Level + MarketStateSignal ORM models
- `config/launchd/com.agentos.levels_eod.plist` — new (1:05 PM PT = 4:05 PM ET weekdays)
- `config/launchd/com.agentos.levels_premarket.plist` — new (6:15 AM PT = 9:15 AM ET weekdays)
- `tests/scripts/test_compute_levels.py` — new (60 tests)
- `tests/scripts/test_setup_detector.py` — added Gate 2 + UNCERTAIN suppression tests
- `context/project_status.md` — WF31 section + System Architecture update
- 5 career docs

Out of Scope:
- WF32: AI trade plan generation (Claude API)
- A12: automated trader daemon
- Multi-symbol support
- Scale-in logic

Acceptance Criteria:
- [x] `--mode eod` reads bars.db, computes top 5 zones with zone_low/zone_high, writes to levels table, writes market_state_signals, sends basic Telegram
- [x] `--mode premarket` reads premarket bars, updates premarket_status and premarket signals in DB, sends Telegram update
- [x] PDH/PDL always in candidate set regardless of touch count
- [x] Zones stored as zone_low/zone_high/price_centroid — never single prices
- [x] Multi-touch scoring: zones with more touches rank higher than single-touch absolute H/L
- [x] Chop zones flagged is_tradeable=false (midpoint between adjacent levels within 2× ATR)
- [x] Gate 2 in setup_detector: alert only proceeds if price within zone where is_tradeable=true AND significance_score >= 2
- [x] Gate 1 refinement: INSUFFICIENT_DATA falls through to tag edge; NEGATIVE_EDGE hard blocks
- [x] UNCERTAIN alerts stored in alerts table but NEVER sent to Telegram
- [x] Two launchd plists in config/launchd/
- [x] `pytest -q` passes (641 tests)
- [x] Career docs updated (5 files)
- [x] System Architecture section updated in project_status.md

Post-Merge Steps (Mac Mini):
1. `alembic upgrade head` — creates levels + market_state_signals tables
2. Restart setup_detector daemon to pick up Gate 2 + Telegram suppression
3. Install new launchd plists for levels_eod and levels_premarket
4. First EOD run will populate levels table; first premarket run updates statuses

---

## Phase WF32 – AI Trade Plan Generation (COMPLETE)

Objective:
Consume WF31 levels + market_state_signals, call Claude Haiku API once per day,
generate a structured trade plan, validate against a JSON schema, store in a new
`trade_plans` table, and send a Telegram message. Replaces the manual ChatGPT
chart submission workflow. Every output is schema-validated — invalid Claude
response = no Telegram, logged error, fail-closed.

Scope:
- `scripts/generate_trade_plan.py` — new; eod + premarket modes; reads DB, calls Claude Haiku, validates, writes trade_plans, sends Telegram
- `schemas/trade_plan.json` — new JSON schema for Claude trade plan response
- `alembic/versions/<hash>_add_trade_plans_table.py` — new migration
- `core_os/db/models.py` — add TradePlan ORM model
- `config/launchd/com.raheem.agentos.trade_plan_eod.plist` — new (1:10 PM PT weekdays)
- `config/launchd/com.raheem.agentos.trade_plan_premarket.plist` — new (6:20 AM PT weekdays)
- `config/launchd/com.raheem.agentos.levels_eod.plist` — renamed from com.agentos.* + Label fixed
- `config/launchd/com.raheem.agentos.levels_premarket.plist` — renamed from com.agentos.* + Label fixed
- `config/launchd/com.agentos.levels_eod.plist` — deleted
- `config/launchd/com.agentos.levels_premarket.plist` — deleted
- `tests/scripts/test_generate_trade_plan.py` — new
- `context/project_status.md` — WF32 section + System Architecture update
- 5 career docs

Out of Scope:
- A12: automated trader daemon
- Multi-symbol support
- Scale-in logic

Acceptance Criteria:
- [x] `--mode eod` reads levels + market_state_signals from DB, calls Claude Haiku API, validates schema, writes to trade_plans table, sends Telegram
- [x] `--mode premarket` reads premarket signals, generates updated plan, sends Telegram
- [x] Schema validation: invalid Claude response → no Telegram, logged error
- [x] Fail-closed: no levels in DB → log warning, exit cleanly
- [x] `--dry-run` prints plan without API call, DB write, or Telegram
- [x] Entry type is Fade or Pullback — never "Responsive"
- [x] Prompt caching on system prompt (cache_control)
- [x] `raw_claude_response` stored in trade_plans for audit
- [x] Kill switch check at entry
- [x] WF31 plists renamed to `com.raheem.agentos.*` with Label fixed
- [x] New plists have pre-filled paths (no `__VENV_PYTHON__` or `__REPO_ROOT__` placeholders)
- [x] `pytest -q` passes
- [x] Career docs updated (5 files)
- [x] System Architecture section updated in project_status.md

Verification:
```bash
python scripts/generate_trade_plan.py --mode eod --dry-run    # prints plan, no API call
python scripts/generate_trade_plan.py --mode premarket --dry-run
pytest -q   # all tests pass
```

---

## Phase WF33 – Backtesting Framework (COMPLETE)

Objective:
Validate the plan-zone trading approach by backtesting historical levels and actual
Claude-generated trade plans against intraday bar data. Two standalone scripts produce
repeatable P&L tables so any strategy parameter change (stop size, target, zone proximity)
can be evaluated before going live.

Scope:
- `scripts/backtest_levels.py` — new; reads levels + bars tables; simulates 1 trade/day at tradeable zones
- `scripts/backtest_trade_plan.py` — new; reads trade_plans + bars; simulates against Claude-generated setup zones
- `artifacts/backtest/` — output directory (gitignored)
- `tests/scripts/test_backtest_levels.py` — new (unit tests for core simulation logic)
- `context/project_status.md` — WF33 section + backlog update
- 5 career docs

Out of Scope:
- WF34: real-time plan-zone monitoring / alerting
- Multi-symbol support in backtest
- Portfolio-level backtesting

Acceptance Criteria:
- [x] `backtest_levels.py` reads levels + bars, simulates 1 trade/day, outputs P&L table
- [x] `backtest_trade_plan.py` reads trade_plans + bars, simulates against actual plan setups
- [x] Both scripts accept `--start` / `--end` date range
- [x] Both scripts accept `--shares`, `--target`, `--stop`, `--proximity-pct` parameters
- [x] `--min-room` filters setups without enough points to next level
- [x] Output saved to `artifacts/backtest/` with timestamped filename
- [x] Summary includes: total P&L, win rate, expectancy, max drawdown
- [x] `artifacts/backtest/` added to `.gitignore`
- [x] `pytest -q` passes (712 tests)
- [x] Career docs updated (5 files)
- [x] System Architecture section updated in project_status.md

Verification:
```bash
python scripts/backtest_levels.py --symbol TSLA --start 2026-05-01 --end 2026-05-18 --shares 100 --target 10.0 --stop 2.5
python scripts/backtest_trade_plan.py --symbol TSLA --start 2026-05-15 --shares 100 --target 10.0 --stop 2.5
pytest -q   # all tests pass
```

---

## Phase A8-HF1 – schwab_fetch_bars Direct Bar Table Write (COMPLETE)

Objective:
Fix gap where bars fetched by `schwab_fetch_bars.py` were saved to JSON artifacts but never
written to the `Bar` SQLite table. `backfill_bars.py` only processes dates with trades in the
journal — so on days with no trades, or before fills are imported, bars are stranded in JSON
and `compute_levels.py` fails with "no bars for today."

Scope:
- `scripts/schwab_fetch_bars.py` — add `_write_bars_to_db()` helper; call after fetch or
  load-from-existing-JSON; skip duplicates via IntegrityError catch; fail-open

Out of Scope:
- No changes to `backfill_bars.py` (still useful for historical backfill)
- No changes to `compute_levels.py`

Acceptance Criteria:
- [x] `schwab_fetch_bars.py` writes bars to `Bar` table after every fetch (new or cached JSON)
- [x] Duplicate bars skipped gracefully (UNIQUE constraint on symbol+timestamp)
- [x] Fail-open: DB write failure does not stop JSON save
- [x] `pytest -q` passes

---

## Phase WF34-HF3 – journal_backup launchd Fix (COMPLETE)

Objective:
Fix `journal_backup` launchd job permanently. Two root causes identified:
1. XML comment inside `<dict>` in plist template caused launchd's runtime parser to silently
   reject the job (plutil passes but launchd rejects inline dict comments).
2. `com.apple.macl` TCC attribute on old log files prevented launchd from writing stdout/stderr.
3. Script exits in <10s when nothing to sync → launchd marks EX_CONFIG, blocks future runs.

Scope:
- `scripts/journal_backup.py` — add `time.sleep(15)` at end to satisfy launchd minimum runtime
- `config/launchd/com.raheem.agentos.journal_backup.plist.template` — remove inline dict comment

Out of Scope:
- No changes to plist schedule or installed plist structure

Acceptance Criteria:
- [x] `time.sleep(15)` added at end of `journal_backup.py`
- [x] Inline XML comment removed from plist template `<dict>` block
- [x] `pytest -q` passes
- [ ] launchd fires at 1:30 PM PT and log updates with today's timestamp (verify tomorrow)

---

## Phase WF32-HF1 – Trade Plan API Key Isolation (COMPLETE)

Objective:
Prevent `run_phase.py` from billing the Anthropic API account instead of using the
Claude Code subscription. `run_phase.py` loads `.env` and the Agent SDK picks up
`ANTHROPIC_API_KEY`, overriding subscription auth. Fix: rename the key used by
`generate_trade_plan.py` to `TRADE_PLAN_API_KEY` so `ANTHROPIC_API_KEY` is not
present in `.env` and `run_phase.py` falls back to subscription auth.

Scope:
- `scripts/generate_trade_plan.py` — read `TRADE_PLAN_API_KEY` instead of `ANTHROPIC_API_KEY`
- Mini `.env` — rename `ANTHROPIC_API_KEY` to `TRADE_PLAN_API_KEY` (manual step, not committed)

Out of Scope:
- No changes to `run_phase.py` — it already falls back to subscription when key is absent

Acceptance Criteria:
- [x] `generate_trade_plan.py` reads `TRADE_PLAN_API_KEY` (not `ANTHROPIC_API_KEY`)
- [x] `pytest -q` passes
- [ ] On Mini: `.env` updated (`ANTHROPIC_API_KEY` → `TRADE_PLAN_API_KEY`); `generate_trade_plan.py` still produces trade plan; `run_phase.py` no longer appears in API usage logs.
  Note: Manual step — rename the key in Mini's `.env` after merging.

---

## Phase WF34-HF2 – journal_backup ThrottleInterval Fix (COMPLETE)

Objective:
Fix `journal_backup` launchd job throttling. After 3 quick exits (rsync fast when
nothing to sync), launchd marked it EX_CONFIG and stopped firing it. Add
`ThrottleInterval=0` to prevent launchd from throttling short-lived scheduled jobs.

Scope:
- `config/launchd/com.raheem.agentos.journal_backup.plist.template` — add `ThrottleInterval 0`

Out of Scope:
- No changes to `journal_backup.py` script logic

Acceptance Criteria:
- [x] `ThrottleInterval 0` added to plist template
- [x] Installed plist updated and reloaded — `launchctl list` shows exit code 0
- [x] `pytest -q` passes

---

## Phase WF34-HF1 – fills_daemon KeepAlive Restart-on-Crash (COMPLETE)

Objective:
Fix `fills_daemon` plist so launchd automatically restarts the daemon on crash without
restarting it after a clean market-close exit. Also fix hardcoded `/Users/raheem` paths
in the plist template (wrong machine — Mini uses `/Users/rmac`).

Scope:
- `config/launchd/com.raheem.agentos.fills_daemon.plist.template` — add `KeepAlive` with
  `SuccessfulExit=false`; fix HOME and PATH to use `/Users/rmac`

Out of Scope:
- No changes to `fills_daemon.py` script logic (exit behavior already correct)

Acceptance Criteria:
- [x] `KeepAlive` with `SuccessfulExit=false` added to plist template
- [x] `/Users/rmac` paths in HOME and PATH (was `/Users/raheem`)
- [x] `pytest -q` passes

---

## Phase WF34 – Plan-Zone Alert Monitor (COMPLETE)

Objective:
Create a real-time daemon (`plan_monitor.py`) that polls the Schwab API every 60 seconds
during market hours, loads today's AI-generated trade plan from the `trade_plans` table,
and fires a Telegram TRADE alert when the current TSLA price enters any setup zone.

Scope:
- `scripts/plan_monitor.py` — NEW daemon (kill switch, DB load, poll loop, Telegram)
- `config/launchd/com.raheem.agentos.plan_monitor.plist` — NEW launchd job (6:30 AM PDT)
- `tests/scripts/test_plan_monitor.py` — NEW unit tests
- `context/project_status.md` — WF34 section + system architecture update

Out of Scope:
- No changes to `domain/`, `adapters/`, `core_os/`, or `schemas/` (WF-track invariant)
- Replacing `setup_detector` (additive only)
- Multi-symbol support

Acceptance Criteria:
- [x] `plan_monitor.py` starts, loads today's trade plan from DB, logs "loaded N setups for YYYY-MM-DD"
- [x] When current price enters a setup zone (within 0.3% buffer), fires Telegram alert with rank, direction, zone, stop, targets
- [x] Each setup fires at most once per session (dedup by rank + zone_low key)
- [x] If no trade plan exists for today, logs and skips (does not crash)
- [x] Kill switch (`config/STOP_TRADING`) checked at startup and each poll cycle
- [x] Exits cleanly at 1:00 PM PST
- [x] `com.raheem.agentos.plan_monitor.plist` fires at 6:30 AM PST weekdays (local time, DST-safe)
- [x] `pytest -q` passes — 751 tests, 0 failures
- [x] Career docs updated (5 files)
- [x] Phase marked COMPLETE in `context/project_status.md`

Verification:
```bash
pytest tests/scripts/test_plan_monitor.py -v
pytest -q
python scripts/plan_monitor.py --dry-run  # if supported
```

---

## Phase WF27 – Intraday P&L: MCP Tool + Telegram /status (COMPLETE)

Objective:
Add live intraday FIFO P&L to two delivery channels: an MCP tool for Claude queries
on Mini, and a Telegram bot so the user can check from their phone without SSH.

Scope:
- `scripts/journal_mcp_server.py` — add `_compute_intraday_pnl()` + `get_intraday_pnl` MCP tool
- `scripts/telegram_bot.py` — new long-polling Telegram bot: `/status`, `/kills`, `/help`
- `config/com.raheem.agentos.telegram_bot.plist.template` — launchd plist for bot daemon
- `tests/scripts/test_journal_mcp_server.py` — `TestGetIntradayPnl` (6 tests)
- `tests/scripts/test_telegram_bot.py` — `TestFormatStatus` + `TestHandleCommand` (11 tests)

Out of Scope:
- Unrealized P&L (requires live quote feed)
- Multi-day P&L (use `get_performance_summary`)
- Telegram webhook (Mini is behind NAT; long-polling is correct)

Acceptance Criteria:
- [x] `get_intraday_pnl` MCP tool returns correct FIFO P&L for mixed BUY/SELL fills
- [x] Open position identified when fills are unbalanced
- [x] Telegram `/status` replies with scorecard matching MCP output
- [x] `/status` blocked with error when kill switch active
- [x] Only responds to configured CHAT_ID — other senders ignored
- [x] launchd plist template included
- [x] All tests pass (`pytest -q`: 512 tests)

---

## Phase WF26 – Log Timestamps Remaining Scripts (COMPLETE)

Objective:
Add `_log(msg, error=False)` helpers with `HH:MM:SS` prefix to all 21 remaining scripts
that had bare `print()` calls, completing the timestamp standardization started in WF24/WF25.

Scope:
- `scripts/backfill_analysis.py` — add `_log`, replace all `print()` calls
- `scripts/backfill_bars.py` — add `_log`, replace all `print()` calls
- `scripts/backlog_reader.py` — add `_log`, replace error-path `print()` only (stdout machine-parsed)
- `scripts/debug_compare_csv_vs_fills.py` — add `_log`, replace all `print()` calls
- `scripts/extract_trade_history.py` — add `_log`, replace all `print()` calls
- `scripts/install_launchd.py` — add `_log`, replace all `print()` calls
- `scripts/journal_derive_trades.py` — add `_log`, replace all `print()` calls
- `scripts/migrate_fill_ids.py` — add `_log`, replace all `print()` calls
- `scripts/pr_prepare.py` — add `_log`, replace all status/progress `print()` calls
- `scripts/replay_alerts.py` — add `_log`, replace all `print()` calls
- `scripts/replay_trading_daily.py` — add `_log`, replace all `print()` calls
- `scripts/run_daily_update.py` — add `_log`, replace all `print()` calls
- `scripts/run_phase.py` — add `_log`, replace non-timestamped `print()` calls
- `scripts/run_trading_daily.py` — add `_log`, replace all non-JSON `print()` calls
- `scripts/scaffold_phase.py` — add `_log`, replace all `print()` calls
- `scripts/schwab_auth.py` — add `_log`, replace status lines (keep token value as bare print)
- `scripts/schwab_fetch_bars.py` — add `_log`, replace all `print()` calls
- `scripts/schwab_fetch_fills.py` — add `_log`, replace all `print()` calls
- `scripts/schwab_token_keepalive.py` — add `_log`, replace all `print()` calls
- `scripts/session_forensic.py` — add `_log`, replace error/status lines (keep report/JSON output)
- `scripts/update_journal_from_export.py` — add `_log`, replace all `print()` calls

Out of Scope:
- `domain/`, `adapters/`, `core_os/`, `schemas/`
- Scripts already updated in WF24/WF25 (`setup_detector.py`, launchd-managed scripts)

Acceptance Criteria:
- [x] All 21 scripts have `_log(msg, error=False)` helper with `HH:MM:SS` prefix
- [x] All informational log lines route through `_log()` to stdout
- [x] All error log lines use `_log(error=True)` to stderr
- [x] Machine-parsed stdout (backlog_reader, JSON mode outputs) untouched
- [x] `pytest -q` passes (456 tests)

---

## Phase WF25 – Log Timestamps (COMPLETE)

Objective:
Add `_log(msg, error=False)` helpers with `HH:MM:SS` prefix to all launchd-managed
scripts that previously used bare `print()` calls. Ensures consistent, timestamped
log output in launchd log files where bare print() output is hard to correlate in time.

Scope:
- `scripts/run_daily_pipeline.py` — add `_log` helper; replace all bare `print()` calls
- `scripts/journal_backup.py` — add `_log` helper; replace all bare `print()` calls
- `scripts/send_morning_report.py` — add `_log` helper; replace all bare `print()` calls
- `scripts/run_autonomous_scheduler.py` — add `_log` helper; replace all bare `print()` calls

Out of Scope:
- `scripts/setup_detector.py` — already has `_log` with correct format (model for this phase)
- Non-launchd scripts (one-off utilities, journal import, etc.)
- `domain/`, `adapters/`, `core_os/`, `schemas/`

Acceptance Criteria:
- [x] `scripts/run_daily_pipeline.py` uses `_log` for all informational/warning output
- [x] `scripts/journal_backup.py` uses `_log` for all informational/warning output
- [x] `scripts/send_morning_report.py` uses `_log` for all informational/warning output
- [x] `scripts/run_autonomous_scheduler.py` uses `_log` for all informational/warning output
- [x] All log lines include `HH:MM:SS` timestamp prefix
- [x] `error=True` routes to stderr; normal output to stdout
- [x] `pytest -v` passes (456 tests)

Verification:
```bash
grep -n "_log\|def _log" scripts/run_daily_pipeline.py scripts/journal_backup.py \
  scripts/send_morning_report.py scripts/run_autonomous_scheduler.py
pytest -v
```

---

## Phase WF17-HF1 – Setup Detector Launchd & Timezone Fixes (COMPLETE)

Objective:
Fix three issues discovered during first live run of the WF17 setup_detector daemon:
(1) stdout buffering prevented logs from flushing to file, (2) daemon used hardcoded
UTC-8 offset causing timestamps to display 1 hour behind actual clock during PDT,
(3) launchd plist fired at 14:25 UTC (6:25 PST / 7:25 PDT) instead of 13:25 UTC (6:25 PDT).

Scope:
- `config/launchd/com.raheem.agentos.setup_detector.plist.template` — add PYTHONUNBUFFERED=1; change fire time from 14:25 to 13:25 UTC
- `scripts/setup_detector.py` — replace `datetime.utcnow() - timedelta(hours=8)` with `datetime.now()` throughout; add poll heartbeat log line

Out of Scope:
- No changes to `domain/`, `adapters/`, `core_os/`, or `schemas/`
- No test changes (behavior fixes only)

Acceptance Criteria:
- [x] `artifacts/logs/setup_detector_launchd.log` flushes immediately (PYTHONUNBUFFERED=1)
- [x] Poll heartbeat timestamps match Mac clock (PDT/PST auto-handled)
- [x] launchd fires at 6:25 AM PDT (13:25 UTC)
- [x] Career docs updated (all 5 files)
- [x] Hotfix marked COMPLETE

---

## Phase A4.2 – fill_id Normalization (COMPLETE)

Objective:
Fix `compute_fill_id` to normalize Exec Time to UTC and round Net Price/Price to 4dp
before hashing, eliminating timezone-change and precision-change induced fill_id
instability. Deliver a one-time migration script to recompute existing fill_ids.

Scope:
- `adapters/broker/tos/import_to_excel.py` — `compute_fill_id` + `import_fills`
- `scripts/run_daily_update.py` — add `--source-tz` arg
- `scripts/update_journal_from_export.py` — add `--source-tz` arg
- `scripts/migrate_fill_ids.py` — new one-time migration script
- `tests/adapters/broker/tos/test_import_to_excel.py` — 3 new test cases

Out of Scope:
- No changes to `core_os/`, `domain/`, or `schemas/`
- No UI or dashboard changes

Acceptance Criteria:
- [x] `pytest -q` passes
- [ ] `python scripts/migrate_fill_ids.py` prints "Migrated N fill_ids"
- [ ] `/daily_update` with current tos_ytd.csv skips all existing fills (0 spurious adds)
- [ ] Career docs updated
- [ ] Phase marked COMPLETE in context/project_status.md

Verification:
```bash
source .venv/bin/activate && pytest -q
python scripts/migrate_fill_ids.py
```

---

## Phase A4.3 – Day-Bounded FIFO (COMPLETE)

Objective:
Fix two related pipeline correctness failures:
1. TOS YTD re-exports include historical fills with slightly different `Net Price`
   precision (e.g. `448.66667` → `448.665`). After A4.2's 4dp rounding, these
   still hash differently, bypassing deduplication and creating phantom day-end
   position imbalances across 24 dates — corrupting P/L and trade counts.
2. The FIFO engine carried open positions across calendar day boundaries; once the
   duplicate fills were present, any residual would cascade across all subsequent months.

Fix: (a) content-based secondary deduplication in `import_fills()` — same fill with
different Net Price precision is now recognized and skipped; (b) day-boundary reset
in `derive_trades()` as a safety net; (c) `validate_daily_flat` changed from
fail-closed to warn-only.

Scope:
- `adapters/broker/tos/import_to_excel.py` — content-based secondary dedup (primary fix)
- `domain/trading/journal/fifo_engine.py` — day-boundary reset in `derive_trades()` (safety net)
- `scripts/journal_derive_trades.py` — `validate_daily_flat`: raise → warn
- `scripts/run_daily_update.py` — remove dead `except ValueError` catch block
- `tests/adapters/broker/tos/test_import_to_excel.py` — 2 new `TestContentDedup` tests
- `tests/domain/trading/journal/test_fifo_engine.py` — 3 new `TestDayBoundedFIFO` tests

Out of Scope:
- No changes to schemas or other scripts

Acceptance Criteria:
- [x] `pytest -q` passes (223 passed; 5 new test cases)
- [x] `/daily_update` with YTD CSV completes without abort; daily flat check passes; 185 fills added (3/25–3/27), 5,293 skipped; 77 new trades; dashboard advances to 2026-03-27
- [x] Re-importing same YTD CSV adds 0 fills (content dedup prevents re-import of Net Price precision variants)
- [x] Dashboard shows latest date ≥ 2026-03-18 after catch-up import
- [x] Career docs updated
- [x] Phase marked COMPLETE in context/project_status.md

Verification:
```bash
source .venv/bin/activate && pytest -q
python scripts/update_journal_from_export.py --raw data/input/raw_export.csv
```

---

## Phase A5 – Schwab API / TOS Pull (COMPLETE)

Objective:
Replace manual TOS CSV export with Schwab Developer API to eliminate the last
daily manual step in the pipeline. Add intraday 1-min OHLCV bar data fetch
for A6 setup classification.

Scope:
- `adapters/broker/schwab/` — new adapter package (oauth_client, api_client, transaction_mapper)
- `scripts/schwab_fetch_fills.py` — daily fill fetch, calls import_fills_from_objects()
- `scripts/schwab_fetch_bars.py` — 1-min OHLCV bar fetch, saves to artifacts/market_data/
- `scripts/schwab_auth.py` — one-time OAuth authorization code CLI
- `config/schwab_config.template.json` — .env key documentation (no secrets)
- `adapters/broker/tos/import_to_excel.py` — add import_fills_from_objects() entry point
- `scripts/run_daily_update.py` — use Schwab API when credentials present, CSV fallback otherwise
- `tests/adapters/broker/schwab/` — transaction mapper + OAuth client tests

Out of Scope:
- TOS CSV adapter unchanged (preserved as fallback)
- Options FIFO/trade derivation (A6 scope)
- launchd/Telegram wiring (WF12 scope, after A5)

One-Time Human Setup:
```bash
# Add to .env:
SCHWAB_CLIENT_ID=<from developer.schwab.com>
SCHWAB_CLIENT_SECRET=<from developer.schwab.com>
SCHWAB_ACCOUNT_NUMBER=<your account number>
# Run one-time browser auth:
python scripts/schwab_auth.py
# Copy printed SCHWAB_REFRESH_TOKEN to .env
```

Result after A5:
Fully automated daily fill import. No manual CSV download needed.
Bar data available for A6 setup classification.

---

## Phase A5.1 – Dashboard Gross P/L, Commissions, and Fees (COMPLETE)

Objective:
Add Gross P/L, Commissions, and Fees rows to the dashboard Latest Day section.
Resolves visible discrepancy between journal net P/L and TOS broker gross P/L
after Schwab API (A5) introduced regulatory fee capture.

Scope:
- `adapters/broker/tos/trade_export.py` — `write_dashboard()` extended with 3 new rows

Out of Scope:
- No changes to FIFO derivation, import, or dedup logic
- No new tests required (no logic changes, additive only)

Acceptance Criteria:
- [x] Dashboard shows Latest Day Gross P/L row
- [x] Dashboard shows Latest Day Commissions row
- [x] Dashboard shows Latest Day Fees row
- [x] Net P/L row preserved unchanged
- [x] All 251 tests pass

---

## Phase A5.2 – Options Tracking (COMPLETE)

Objective:
Add options net premium tracking to the dashboard. Options fills are already stored in
`fills_clean` but are excluded from FIFO derivation. This phase makes options activity
visible on the dashboard via a cash-flow-basis section.

Scope:
- `domain/trading/journal/models.py` — add `raw_spread` field to Fill dataclass
- `adapters/broker/tos/fill_reader.py` — populate raw_spread on every Fill
- `adapters/broker/tos/trade_export.py` — `write_dashboard()` options_fills parameter + section
- `scripts/run_daily_update.py` — compute options fills and pass to write_dashboard

Out of Scope:
- Per-contract FIFO (requires full option symbol — not in current fills data)
- Options in daily/weekly/monthly analysis artifacts
- Expiration or assignment handling
- Options fills in trades_derived sheet

Acceptance Criteria:
- [x] `raw_spread` field added to Fill dataclass (domain/trading/journal/models.py)
- [x] fill_reader populates raw_spread on every Fill regardless of stock_only mode
- [x] `write_dashboard()` accepts `options_fills` parameter (default None, backward-compatible)
- [x] Dashboard shows "Options (cash flow basis)" section with 3 rows when options fills present
- [x] Dashboard shows Options Contracts Traded (all-time sum of fill quantities)
- [x] Dashboard shows Options Net Premium (all-time net cash flow in dollars)
- [x] Dashboard shows Options Latest Day Net Premium for most recent day with options activity
- [x] `run_daily_update.py` passes options fills to write_dashboard
- [x] Print message updated to show options fill count
- [x] All 251 existing tests pass

Verification:
```bash
pytest -v
python scripts/run_daily_update.py --help
```

---

## Phase A5.3 – Schwab OAuth Refresh Token Persistence (COMPLETE)

Objective:
Fix the Schwab OAuth refresh token expiry bug. The daily pipeline (launchd 13:15 PST)
failed on 2026-04-10 because the refresh token in `.env` went stale after 7 days.
`oauth_client.py` receives a new `refresh_token` in every successful token refresh
response but never saves it back to `.env`. Fix: persist it with `dotenv.set_key()`
after each successful refresh so the token chain self-renews on every pipeline run.

Scope:
- `adapters/broker/schwab/oauth_client.py` — persist new refresh token after each refresh
- `tests/adapters/broker/schwab/test_oauth_client.py` — new unit tests
- `context/project_status.md` — this section + backlog cleanup

Out of Scope:
- No changes to `domain/`, `core_os/`, `schemas/`, or `scripts/`

Acceptance Criteria:
- [x] `_refresh_access_token()` calls `dotenv.set_key()` when response includes `refresh_token`
- [x] New `env_path` param wired through `__init__` and `from_env()`
- [x] Unit test: mock token endpoint → verify `.env` updated with new refresh token
- [x] Unit test: no `refresh_token` in response → `set_key` not called
- [x] `pytest -q` passes (all existing + new tests)
- [x] Career docs updated (5 files)
- [x] A5.3 phase section added and marked COMPLETE in `context/project_status.md`
- [x] Backlog section updated (WF12–14 + A5 struck; A6 ← next up)

Verification:
```bash
pytest -q
```

---

## Phase A6 – Tagging, Rule Compliance & Decision Quality (COMPLETE)

Objective:
Auto-compute 12 classification tags + MAE/MFE for every trade in `trades_derived`
using intraday bar data and derived context.

Delivered:
- `domain/trading/journal/tag_engine.py` — all auto-computed tag logic (auction_state,
  setup_tag, trade_allowed, location_tag, market_state, acceptance_type, setup_quality,
  vwap_condition, entry_type, decision_quality, mae, mfe)
- `domain/trading/journal/models.py` — 14 new fields added to Trade dataclass
- `adapters/broker/tos/trade_export.py` — extended to 28 columns (15–28); manual fields
  (execution_quality, mistake_tag) preserved via snapshot-before-clear
- `scripts/journal_derive_trades.py` — tag_engine called after FIFO, before export
- `tests/domain/trading/journal/test_tag_engine.py` — 53 unit tests; all passing

Key behaviors:
- Fail-open: missing bar files → empty tags (pipeline never crashes)
- Manual fields preserved across re-runs (snapshot idempotency)
- `trade_allowed` enforces oversize (>150 shares) and chasing (60s) rules
- `decision_quality` derived from composite of 5 sub-criteria
- MAE/MFE computed from 1-min holding-period bars

AC status:
- [x] All tag types correct (auction, setup, location, market, acceptance, setup_quality,
      vwap_condition, entry_type, decision_quality, mae, mfe, trade_allowed)
- [x] fail-open for missing bars (setup_tag="", mae=mfe=0.0)
- [x] execution_quality and mistake_tag never overwritten
- [x] Snapshot idempotency test passes
- [x] pytest -q passes (309 tests)
- [x] Career docs updated (5 files)
- [x] Backlog section updated (A6 struck; A7 ← next up)

Depends on: A5 (bar data)

Result after A6:
Per-trade setup classification and rule compliance rate available for A7 analytics.

---

## Phase A7 – Analytics & Performance Intelligence (COMPLETE)

Objective:
Compute a historical edge table from all tagged trades (Mar 5 2026 onwards) that answers:
which tag combinations produced positive expectancy? Saves `artifacts/edge_table/edge_table.json`
as the primary WF17 consumption artifact and exposes a `lookup_edge()` function for real-time use.

Scope:
- `scripts/compute_edge_table.py` — computation script (kill switch, audit, schema gate)
- `core_os/schemas/edge_table.schema.json` — JSON schema for output validation
- `.claude/commands/edge_analysis.md` — slash command wrapper
- `tests/scripts/test_compute_edge_table.py` — unit + integration tests

Out of Scope:
- No changes to `domain/`, `adapters/`, journal pipeline scripts, or existing slash commands
- Do not modify `session_forensic.py` or `backfill_analysis.py`

Constraints:
- Analytics must derive strictly from deterministic trade data
- No external heuristics or speculative inference
- Full A-track requirements: kill switch, audit events, input snapshot, schema gate

Acceptance Criteria:
- [x] `pytest tests/scripts/test_compute_edge_table.py` passes (all test classes)
- [x] `pytest -q` full suite passes
- [x] `artifacts/edge_table/edge_table.json` generated with valid schema
- [x] `artifacts/edge_table/YYYY-MM-DD.md` generated
- [x] Kill switch check verified (exit code 1 when STOP_TRADING present)
- [x] Audit events emitted (edge_table_start through edge_table_complete)
- [x] Input snapshot saved to audit log dir
- [x] `lookup_edge()` importable and returns correct fallback behavior
- [x] `/edge_analysis` command works end-to-end
- [x] Career docs updated (all 5 files)
- [x] Phase A7 marked COMPLETE

Depends on: A6 (tags)

---

## Phase A8 – SQLite Bar Migration (COMPLETE)

Objective:
Migrate `artifacts/market_data/YYYY-MM-DD/SYMBOL_1min.json` flat files into a SQLite
database via SQLAlchemy ORM + Alembic. Enables single-query cross-date bar lookups and
provides the fast, queryable foundation that A10 (MCP server) will expose.

Scope:
- `core_os/db/__init__.py`, `core_os/db/engine.py`, `core_os/db/models.py` — new DB layer
- `alembic/`, `alembic.ini` — Alembic migration setup + initial `bars` table migration
- `scripts/migrate_bars_to_sqlite.py` — one-time migration: reads all existing JSON files, inserts into SQLite
- `data/bars.db` (`.gitignore`d) — SQLite database, `bars` table with UniqueConstraint(symbol, timestamp)
- `scripts/backfill_bars.py` — write to SQLite AND keep JSON as backup
- `domain/trading/journal/tag_engine.py` — `_load_bars()` reads SQLite first, falls back to JSON
- `core_os/schemas/bars_migration.schema.json` — output schema for migration summary artifact
- `tests/scripts/test_migrate_bars_to_sqlite.py` — new unit tests
- `.gitignore` — add `data/bars.db`
- `pyproject.toml` — add `sqlalchemy` and `alembic` dependencies

Out of Scope:
- `scripts/setup_detector.py` — live polling still uses API; historical bar read optional
- Options FIFO, intraday daemon, MCP server (later phases)

Depends on: A7

Acceptance Criteria:
- [x] `core_os/db/models.py` defines `Bar` with UniqueConstraint on (symbol, timestamp)
- [x] `alembic upgrade head` creates `bars` table cleanly
- [x] `migrate_bars_to_sqlite.py` migrates all existing JSON files; exits 0
- [x] Re-running migration is idempotent (no duplicate rows)
- [x] `backfill_bars.py` writes to SQLite AND keeps JSON backup
- [x] `tag_engine._load_bars()` reads from SQLite first, falls back to JSON
- [x] Kill switch blocks migration
- [x] Audit events fire for migration start/complete
- [x] `pytest -q` passes (all existing tests + new migration tests)
- [x] `data/bars.db` is in `.gitignore`
- [x] `sqlalchemy` and `alembic` added to `pyproject.toml` dependencies
- [x] Career docs updated (all 5 files)
- [x] Phase marked COMPLETE in `context/project_status.md`

Verification:
```bash
# Run migration
python scripts/migrate_bars_to_sqlite.py
# Expected: all JSON files processed, bars inserted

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

# Full test suite
pytest -q
```

---

## Phase A9 – Intraday Fills Daemon (COMPLETE)

Objective:
Poll the Schwab transactions endpoint every 60 seconds during market hours and
persist new fills to a new `intraday_fills` SQLite table in `data/bars.db`.
Fills are available intraday for A10 MCP queries without touching `journal.xlsx`
during the trading session.

Scope:
- [x] `scripts/fills_daemon.py` — polling daemon (6:25–13:05 Pacific, 60s interval)
  - Kill switch aware (`core_os.safety.kill_switch`)
  - Schema gate: validates raw Schwab response against `schemas/schwab_transactions.json`
    before any field access; validation failure skips poll cycle, daemon keeps running
  - Input snapshot saved to `artifacts/intraday_fills/YYYY-MM-DD/HHMMSS_raw.json`
    before any mapping (A-track deterministic replay invariant)
  - Idempotent upsert on `external_trade_id` (INSERT OR IGNORE via SQLAlchemy)
  - Audit events via `core_os.audit.AuditLogger` for each poll cycle
  - `--dry-run` flag: prints fills without writing to DB
  - `--once` flag: single poll then exit (useful for testing)
- [x] `core_os/db/models.py` — `IntradayFill` ORM model added
- [x] `alembic/versions/803766211c78_add_intraday_fills_table.py` — migration
- [x] `schemas/schwab_transactions.json` — new JSON schema (first schema in repo)
- [x] `config/launchd/com.raheem.agentos.fills_daemon.plist.template` — launchd plist
- [x] Tests: `tests/scripts/test_fills_daemon.py` (kill switch, schema, upsert, snapshot)
      and `tests/core_os/db/test_intraday_fill_model.py` (model round-trip + unique constraint)

Depends on: A8 (SQLite bars DB and Alembic migration infrastructure)

---

## Phase A10 – MCP Server for Journal Workbook (COMPLETE)

Objective:
Claude queries trade data, fills, bars, and edge table directly in conversation —
no script runs, no file reads, no context-burning data dumps. Enables real-time
"how am I trading today?" when A9 fills daemon is running.

Scope:
- [x] `mcp>=1.0.0` added to `pyproject.toml`
- [x] `scripts/journal_mcp_server.py` — 6 tools: `get_intraday_fills`, `get_trades`, `get_today_summary`, `get_edge`, `get_bars`, `get_performance_summary`
- [x] All timestamps returned in Pacific time
- [x] Kill switch check at every tool call; all tool calls blocked with clear error if active
- [x] Audit event per tool call via `AuditLogger`
- [x] `config/mcp_settings_template.json` — installation template for Claude Code MCP config
- [x] 16 tests passing across all 6 tools + kill switch

Depends on: A8 (SQLite bars), A9 (intraday fills in system)

Installation (post-merge, on Mac Mini):
Edit `~/.claude/claude_desktop_config.json` — add journal server entry from
`config/mcp_settings_template.json`, replacing `__VENV_PYTHON__` and `__REPO_ROOT__`.

---

## Phase A11 – Journal SQLite Migration (COMPLETE)

Objective:
Migrate `journal.xlsx` fills and trades data to SQLite (`bars.db`), replacing openpyxl
throughout the pipeline. The dashboard tab is replaced by a `get_summary` MCP tool.

Scope:
- `core_os/db/models.py` — add FillRecord + TradeRecord ORM models
- `alembic/versions/` — new migration: fills + trades tables
- `scripts/migrate_journal_to_sqlite.py` — one-time idempotent migration script
- `adapters/broker/tos/import_to_excel.py` — add write_fills_to_db() (dual-write)
- `adapters/broker/tos/trade_export.py` — add export_trades_to_db() + _compute_summary()
- `adapters/broker/tos/fill_reader.py` — add read_fills_from_db()
- `scripts/journal_mcp_server.py` — add get_fills, get_trades, get_summary tools
- `scripts/compute_edge_table.py` — switch to SQLite reader
- `scripts/session_forensic.py` — switch to SQLite reader
- `scripts/schwab_fetch_fills.py` — dual-write to SQLite after xlsx
- `scripts/run_daily_update.py` — remove write_dashboard() call; add export_trades_to_db()
- Tests: test_models_a11.py, test_migrate_journal.py, test_trade_export_sqlite.py, test_journal_mcp_server.py updates

Out of Scope:
- Deleting journal.xlsx (kept as archive)
- Options FIFO derivation
- Dashboard sheet deletion (left in xlsx, just stop writing to it)

Acceptance Criteria:
- [x] `fills` table in bars.db with fill_id UNIQUE constraint
- [x] `trades` table in bars.db with trade_id UNIQUE constraint
- [x] `migrate_journal_to_sqlite.py` reads journal.xlsx → inserts into SQLite; idempotent on re-run
- [x] `import_to_excel.py` writes fills to SQLite `fills` table (dual-write)
- [x] `trade_export.py` writes trades to SQLite `trades` table; manual fields preserved across re-derivation
- [x] `fill_reader.py` reads fills from SQLite by date
- [x] `compute_edge_table.py` reads from SQLite (with xlsx fallback)
- [x] `session_forensic.py` reads from SQLite (with xlsx fallback)
- [x] `journal_mcp_server.py` exposes `get_fills`, `get_trades`, `get_summary` MCP tools
- [x] `get_summary` returns all dashboard metrics (same computation, same numbers)
- [x] Re-running derivation for a date with manual fields: execution_quality and mistake_tag survive
- [x] `pytest -q` passes with no regressions (546 passed, 0 failures)
- [ ] Career docs updated (5 files)
- [x] System Architecture section in project_status.md updated

Verification:
```bash
source .venv/bin/activate && pytest -q
python scripts/migrate_journal_to_sqlite.py
# Re-run: should show 0 inserts (idempotency)
python scripts/migrate_journal_to_sqlite.py
```

Depends on: A10 (MCP server, bars.db infrastructure)

---

## Backlog (sequenced)

### WF Deferred (small, unblocked, any order)
- ~~**Per-step timestamps in run_phase.py**~~ — ✅ shipped in WF11
- **Backfill .md files for ~46 historical dates** — low priority; `scripts/backfill_analysis.py` generates quantitative JSON; .md summaries were never created for historical dates. `/session_forensic --date` can regenerate any date on-demand.
- ~~**Weekly JSON sidecar**~~ — superseded by A10 MCP server; Claude queries trades directly for any date range without JSON intermediary.
- ~~**Monthly JSON sidecar**~~ — superseded by A10 MCP server; same reasoning.
- **Update `/daily_update` slash command** — ✅ shipped in WF11 (now calls `run_daily_update.py`)
- ~~**WF12 — launchd + Telegram bot**~~ — ✅ COMPLETE (launchd plist templates, Telegram morning report delivery, MEMORY.md injection into run_phase.py)

### A-Track (sequenced, each depends on prior)
1. ~~**A5 — Schwab API / TOS Pull**~~ — ✅ COMPLETE (incl. A5.1–A5.3 sub-phases)
2. ~~**A6 — Tagging & Rule Compliance**~~ — ✅ COMPLETE
3. ~~**A7 — Analytics & Performance Intelligence**~~ — ✅ COMPLETE (edge table, lookup_edge, /edge_analysis command)
4. ~~**A8 — SQLite Bar Migration**~~ — ✅ COMPLETE (SQLAlchemy ORM + Alembic; tag_engine reads SQLite first, falls back to JSON; idempotent migration script)
5. ~~**A9 — Intraday Fills Daemon**~~ — ✅ COMPLETE (fills_daemon.py polls every 60s; intraday_fills table in bars.db; schema-gated + kill-switch + input snapshot)
6. ~~**A10 — MCP Server for Journal Workbook**~~ — ✅ COMPLETE (journal_mcp_server.py; 7 tools incl. get_intraday_pnl; kill-switch + audit; Pacific timestamps; telegram_bot.py /status from phone)
7. ~~**A11 — Journal SQLite Migration**~~ — ✅ COMPLETE (fills + trades tables in bars.db; dual-write; _compute_summary() MCP tool; SQLite-first readers with xlsx fallback; 546 tests pass)
8. **A12 — Full Trade Automation** (design required before implementation; crosses advisory-only invariant)
   - Gate chain: WF30 (pattern edge) → WF31 (level detection) → WF32 (AI trade plan) → **WF33** (backtest validation) → WF34 (real-time plan-zone alerts) → A12

### WF Gate Chain (A12 prerequisites, sequenced)
- [x] **WF30** — Alert outcome feedback loop; pattern_edge.json; Gate 1 (NEGATIVE_EDGE hard block)
- [x] **WF31** — Level detection engine; levels + market_state_signals tables; Gate 2 (level proximity); UNCERTAIN suppression ← COMPLETE
- [x] **WF32** — AI trade plan generation (Claude Haiku API reads levels + market_state_signals; outputs trade_plans table + Telegram; plist rename) ← COMPLETE
- [x] **WF33** — Backtesting framework: backtest_levels.py + backtest_trade_plan.py; validates plan-zone P&L before going live ← COMPLETE
- [x] **WF34** — Real-time plan-zone monitoring: daemon watches price entering WF32 setup zones, fires Telegram alerts ← COMPLETE
- [ ] **A12** — Full trade automation (1-share live Schwab; automated.db; daily pipeline excludes automated fills)

### WF Deferred (post-A8, unblocked)
- ~~**WF21 — API Key Auth for pipeline**~~ — ✅ COMPLETE — `run_daily_pipeline.py` and `run_phase.py` now pass `ANTHROPIC_API_KEY` via `env=` to Agent SDK; pipeline no longer depends on Claude Code session auth.
- ~~**WF22 — Alert Journal**~~ — ✅ COMPLETE — `alerts` table in bars.db; `replay_alerts.py` computes hypothetical P&L; wired into `run_daily_pipeline.py` with Telegram delivery.
- ~~**Autonomous Scheduler**~~ — ✅ COMPLETE (WF23): `backlog_reader.py` + `run_autonomous_scheduler.py` + `--auto-pr` on `run_phase.py`; launchd plist template schedules weekday 08:00 runs.

### Infrastructure
- **Semi-trade automation** — ✅ WF17 COMPLETE: `setup_detector.py` daemon detects setups in real-time and sends Telegram alerts with A7 edge data + TRADE/NO-TRADE gate. Real-time session awareness (intraday fills + "how am I trading?") delivered by A9 + A10.
- **core_os full integration** — A5 Schwab path currently bypasses core_os runner, audit trail, and schema validation. `CLAUDE.md` Definition of Done now enforces schema gate + audit event + kill switch for all future A-track phases. Existing gaps in A5 to be remediated as part of A6 or a dedicated A5.1 cleanup. Trigger: semi-automation phase when audit trail and kill switch become non-negotiable.
- **Repo split: core-agent-os vs trading-adapter** — current repo mixes the portable framework (`core_os/`, governance, `run_phase.py`) with trading-specific code (`domain/trading/`, `adapters/broker/`, `.claude/commands/`). To package core_os as a standalone product (give to another user or open-source), these must be separated: `core-agent-os/` (portable foundation) + `trading-adapter/` (private domain, depends on core). Trigger: when a second domain (CRE, SaaS) is added, or when productizing for external use.

---

# Current Stable State (`develop`)

- Deterministic CSV ingestion
- Idempotent Excel append
- Canonical domain model structure
- CI verified
- Clean architecture separation
- Raw data preserved
- Spreadsheet intentionally incomplete pending A2–A7 (A8 complete; bar data now queryable via SQLite)

---

# System Invariants

- All parsing must be deterministic.
- No silent column renaming.
- No implicit type coercion.
- No mutation of original raw data.
- Canonical mapping must be explicit and test-backed.
- Trade derivation must be reproducible.
- Manual tagging fields must never be overwritten.
- All changes go through PR review.
- `pytest` must pass before merge.
- No direct commits to protected branches.

---

## Phase Governance Rule

Each phase follows a strict transition protocol:

1. Implement phase scope fully.
2. Merge into `integration`.
3. Promote `integration` → `develop`.
4. Confirm CI green and invariants satisfied.
5. Update `project_status.md` to mark phase complete.
6. Begin next phase.

No phase work begins before the previous phase is:
- Implemented
- Tested
- Merged
- Promoted
- Documented

This ensures deterministic progression and prevents scope overlap.

Additional governance requirements:
- Tests (`pytest -q`) must pass before phase promotion.
- All phase acceptance criteria must be satisfied.
- Architect Checkpoint required before merge (see `context/architect_checkpoint_template.md`).
- No scope drift beyond the defined phase boundary.

---

# Execution Rule

No new adapters.
No RAG experimentation.
No SaaS work.
No workflow refactors.
No governance expansion.
Exception: WF-track phases (docs/scripts-only, no domain/adapter/invariant changes) are permitted.

Complete Phase A2 → A6 before expanding scope.
