# Executive Resume

## Senior Technical Architect — Financial Data Systems

---

## Summary

Designed and delivered a phase-gated, deterministic architecture for financial data processing. Built from zero with strict governance: no silent data corruption, no implicit assumptions, every operation auditable and reproducible. Two foundation phases delivered on a governed branch model with CI enforcement and architect-level review on every merge.

---

## Leadership & Architecture

### System Integrity by Design

- Established **fail-closed defaults** across the entire data pipeline. Invalid input is rejected immediately — never silently accepted, never coerced into an assumed shape.
- Implemented **content-based deduplication** using cryptographic hashing. Eliminates duplicate records across any number of data imports without manual intervention.
- Enforced **financial-grade precision** throughout. All monetary values use exact decimal representation — no floating-point rounding errors in financial calculations.

### Risk Mitigation

- Designed and deployed a **kill switch** — a file-based emergency stop that overrides all system behavior. Activatable in seconds, no code deployment required.
- Built **schema-first validation** for all system inputs and outputs. Data contracts are enforced at system boundaries before processing begins.
- Implemented **append-only audit logging** with automatic redaction of sensitive fields. Every operation is recorded; no audit entry can be modified after creation.

### Governance Model

- Established a **four-stage branch hierarchy** (feature → integration → develop → main) with PR-only merge policy on all protected branches.
- Created an **Architect Checkpoint** — a required 6-point review on every pull request covering boundary cleanliness, invariant enforcement, blast radius, and next-phase readiness.
- Enforced **CI-gated merges** — automated test suite must pass before any code reaches staging or production branches.
- Applied **phase-gated development** — each phase has explicit acceptance criteria, and no subsequent phase begins until the prior phase is implemented, tested, merged, promoted, and documented.
- Implemented **automated PR preparation pipeline** — a 7-step machine-enforced validation of governance rules (diff scope, restricted paths, test passage, template compliance) before any code review. Objective acceptance criteria verified automatically; subjective criteria preserved for human sign-off.

### Deterministic Reproducibility

- Achieved **100% deterministic output** — identical inputs always produce identical results, verified through automated replay infrastructure.
- Designed **timezone-aware normalization** for cross-timezone financial data. Timestamps stored as UTC internally, converted for display. DST transitions handled correctly.
- Built **idempotent workflows** — any operation can be safely re-run without producing duplicates, overwriting data, or corrupting downstream systems.

---

## Architectural Invariants (Enforced)

These are not aspirations — they are tested, CI-enforced guarantees:

- No silent data corruption. Every invalid input produces an explicit, contextual error.
- No implicit type coercion. All raw data loaded as strings; type conversion is explicit and validated.
- No mutation of source data. Original records are preserved; canonical representations are derived, not modified in place.
- No manual tagging data overwritten. System columns and user columns are strictly separated.
- No merge without automated tests passing.
- No phase promotion without acceptance criteria satisfied.

---

## Delivered Phases

### Phase A1 — Raw Data Ingestion
Deterministic ingestion of broker CSV exports with cryptographic deduplication, idempotent Excel automation, and dashboard formula preservation. Full test coverage. CI operational.

### Phase A2 — Canonical Data Mapping
Timezone-aware normalization, fail-closed type parsing, row-atomic canonical population, and decimal-precision financial mapping. Comprehensive integration tests including DST edge cases and determinism verification.

### Phase WF2 — PR Preparation Automation
Automated PR validation pipeline enforcing governance rules before code review. Rule-based acceptance criteria checkbox patching, convention-based PR title generation, and structured artifact output for downstream tooling. `/pr` command updated (A10) to include a post-create Copilot review reminder — establishes Copilot review as a standard step in the phase closeout workflow. The system governs its own development process using the same rigor it applies to data.

### Phase WF4 — Daily Ops Automation
Single-command daily journal update pipeline. Eliminated multi-step manual process and silent data-loss failure mode caused by missing `--account` flag. Diagnosed and fixed production fill_id hash instability that caused full re-import of 3,600+ historical fills on every new export. Idempotency verified in production: re-run same CSV → 0 added, 3,740 skipped.

### Phase A3.2 — Fill-ID Stability Fix
Diagnosed and fixed a production fill_id hash instability that silently doubled all P/L figures on every Monday YTD re-export. Root cause: positional sort index used as tiebreaker meant any new historical fill inserted mid-sort rotated all subsequent fill_ids → full re-import on every run → 2x P/L across the board. Fix: replaced with occurrence-counter tiebreaker (stable by content, not position). Data recovery: cleared journal, reimported 4,248 fills from YTD CSV, re-derived 1,793 trades. Correct figures restored and verified against known-good backup.

### Phase A3.1 — Import Pipeline Architectural Cleanup
Removed production footgun where omitting `--account` silently imported fills invisible to the derive step. Canonical columns A–K now always populated; `account` is a data field, not a behavior gate. `/implement_plan` governance command hardened with explicit commit step: scope verification, selective staging, conventional commit message.

### Phase A4 — Dashboard Activation
Automated P/L dashboard that populates on every pipeline run. Metrics include: Net P/L, Win Rate, Latest Day P/L, Avg Daily Gain, Avg Daily Loss (excl. top 5 worst days), Monthly P/L, Yearly P/L, top 5 biggest loss/gain days, monthly P/L excluding worst days, monthly P/L with worst days capped at -$250, and First 5 Min vs Rest of Day analysis. Python-written values replace fragile Excel formulas. Verified live: removing 5 worst days flips all 3 months positive; avg daily gain +$133/day vs avg daily loss (excl. outliers) -$76/day. First real end-to-end test of full governance automation revealed five missing steps across `/phase_close` and `/promote` — all identified, fixed, and committed in-phase. Both commands now enforce pre-conditions, commit side effects, and clean up branch state automatically.

### Phase A4.1 — Governance & Dashboard Cleanup
Corrected branch policy across 6 locations (feature branches now baseline from `develop` not `integration`). Added `/promote_done` command to automate post-merge finalization steps. Expanded dashboard with Latest Day Trades count row alongside Latest Day P/L — trade volume context without manual workbook lookup. Formally checked off 10 deferred acceptance criteria across three COMPLETE phases (A3.1, A3.2, A4) verified through live pipeline runs.

### Phase WF5 — Settings Hook
Added `PreToolUse` hook to `.claude/settings.json` that auto-restores the file before any `git add` or `git commit`, preventing session-accumulated Bash permission entries from being committed. Replaced 15 stale exact-match allow entries with 5 pattern-based entries covering all git operations, pytest, and project scripts. Unblocks autonomous agent runs (WF6+): agents can run headlessly without approval prompts.

### Phase WF6 — Agent SDK Orchestrator
Delivered `scripts/run_phase.py`: a single command that drives the full phase lifecycle headlessly (branch creation → implementation → pytest gate → PR generation). Added `/phase_start` step 5b to capture spec content to `NOTES.md` automatically — `run_phase.py` reads it as the implementation prompt. WF7 was the first phase driven entirely via this orchestrator.

### Phase WF7 — Daily Analysis Command
Delivered `/daily_analysis`: a command that generates a structured daily trading summary from `journal.xlsx`, prints it to screen, and saves `YYYY-MM-DD.json` + `YYYY-MM-DD.md` to `artifacts/trading_analysis/`. Combines deterministic Python computation (cumulative P&L curve, max drawdown with root-cause attribution, max run-up, long/short breakdown, oversized positions, opening range analysis) with Claude-generated qualitative observations (directional bias, chasing detection, discipline notes, two-sentence verdict). Machine-readable JSON artifacts provide the data foundation for future `/weekly_review` and `/performance_trends` commands.

### Phase WF8 — Daily Intelligence Enhancement
Extended the daily analysis system with per-side avg_win/avg_loss metrics, per-trade expectancy computed from the journal, and a `--all-time` flag that aggregates all historical sessions in a single run. `/weekly_analysis` augmented with direction profitability breakdowns and a Claude-generated Friday Week Wrap. Diagnosed a production data-integrity incident: timezone change (PT→ET) caused SHA-256 fill_id collisions that would have silently re-imported 5,251 existing fills and doubled all P/L figures — caught before any data was corrupted. Designed the human-AI collaboration boundary for autonomous phase execution: Claude handles all pre-PR steps including `gh pr create`; protected-branch GitHub merges are the human authorization gate. `backfill_analysis.py` populated 46 historical dates in one run. `run_phase.py` extended with `--spec-file` for headless spec injection.

### Phase A4.2 — fill_id Normalization
Eliminated a class of silent journal corruption: TOS timezone changes (PT→ET) invalidated every SHA-256 fill_id, causing 0 deduplication matches and full journal re-import on next `/daily_update`. Net Price decimal precision drift was a second independent failure source. Fixed `compute_fill_id` to normalize Exec Time to UTC and round numeric fields before hashing. Delivered one-time migration script recomputing all 5,290 existing fill_ids. Deduplication invariant now holds across timezone changes and export precision drift.

### Phase A4.3 — Day-Bounded FIFO & Content-Based Deduplication
Diagnosed and resolved a two-layer pipeline failure: TOS YTD re-exports included 163 historical fills with floating-point `Net Price` precision drift that bypassed fill_id deduplication; the FIFO engine's cross-day carry-over amplified these phantom fills into a cascading corruption that froze trade derivation at February 27 (0 March trades). Primary fix: content-based secondary deduplication in `import_fills()` excluding `Net Price` — re-exports of the same fill with different precision are now recognized and skipped without requiring a migration. Safety net: day-boundary reset in `derive_trades()`. Journal accuracy verified against known-good reference: 2,229 pre-3/25 trades and P/L match exactly after cleanup.

### Phase WF9 — Monthly Analysis Command
Completed the daily→weekly→monthly intelligence hierarchy with `/monthly_analysis`. Aggregates daily JSON artifacts into a full monthly view: total P&L, win/loss days, week-by-week ISO breakdown, outlier-capped P&L, direction profitability, per-trade expectancy, discipline metrics, and prior-month comparison. Added Opening Range Analysis section showing OR gross loss, gross win, and net P&L for the month — isolating the 6:30–7:00 AM window as a distinct behavioral dimension. Extended `/daily_analysis` to persist OR P&L fields in the artifact going forward; journal-query fallback covers historical months without re-runs. Verified March 2026: OR Net P&L -$622.06 across 17/18 concentrated days on a month that ended nearly flat at -$29.20.

### Phase WF10 — Daily Reminder Command
Delivered `/daily_reminder`: pre-session behavioral coaching that quantifies recurring violations across the last N sessions. Three standing rules (direction limit, size gate, opening range) are hardcoded verbatim — not subject to paraphrase. CRITICAL/WARNING/OK tiers computed from real violation-rate data; CRITICAL alerts sorted first with concrete evidence citations. Python loader distinguishes qualitative from quantitative sessions for accurate denominators. Output is Telegram-paste ready: plain text, ≤60 chars per line, ALL CAPS headers, no markdown. Complements `/morning_report` (single-session) with cross-session pattern evidence.

### Phase WF11 — WF Cleanup Bundle
Wired `/daily_update` to the Schwab-aware pipeline — command now auto-selects API vs CSV path at runtime via `SCHWAB_CLIENT_ID`. Added per-step timing to `run_phase.py`: every autonomous phase execution now logs start time and elapsed per stage. Backlog entries for weekly/monthly JSON sidecars recorded.

### Phase A5 — Schwab API / TOS Pull
Eliminated the last manual step in the daily pipeline. Replaced TOS CSV export with Schwab Developer API: OAuth 2.0 token lifecycle, idempotent transaction import via `schwab_<activityId>` fill IDs (collision-free with existing SHA-256 CSV IDs), and 1-min OHLCV bar data saved for A6 setup classification. CSV path preserved as fallback. `run_daily_update.py` auto-selects Schwab path when credentials are configured. 28 new tests; 251 total passing.

### Phase A5.1 — Dashboard Gross P/L, Commissions, and Fees
Resolved a visible P/L discrepancy between journal dashboard and broker app introduced when Schwab API fills began including regulatory fees absent from TOS CSV. Dashboard Latest Day section now shows four rows: Gross P/L, Commissions, Fees, Net P/L — making the full broker statement reconcilable by inspection. Root cause: SEC + FINRA TAF fees ($45.77 on a high-volume TSLA day) were the first instance of fee data reaching the journal.

### Phase A5.2 — Options Tracking
Made options fills visible on the dashboard for the first time. Added `raw_spread` field to the `Fill` dataclass; `fill_reader.py` now populates it on every fill. `write_dashboard()` extended with `options_fills` parameter (backward-compatible default `None`) that appends an "Options (cash flow basis)" section: Contracts Traded, Net Premium (all-time), and Latest Day Net Premium. Cash flow computed with 100x per-contract multiplier and side sign. No per-contract FIFO attempted — option symbol not available in raw fill data; section labeled clearly as cash flow basis. 251 tests passing.

### Phase A5.3 — Schwab OAuth Refresh Token Persistence
Fixed the silent OAuth expiry bug that killed the daily launchd pipeline after 7 days. `_refresh_access_token()` now calls `dotenv.set_key()` to persist the new refresh token to `.env` after every successful refresh, making the token chain self-renewing. `env_path` threaded through `__init__` and `from_env()` with fail-safe guards (no-op if path unset or file absent). 5 new unit tests added; zero regressions.

### Phase WF12 — launchd + Telegram + MEMORY.md Injection
Completed the automation stack: daily pipeline now runs unattended at 17:30 PST via launchd; morning report delivered to Telegram at 06:15 PST via `send_morning_report.py`. Template + install script pattern keeps machine-specific paths out of git — `install_launchd.py` resolves `__VENV_PYTHON__` and `__REPO_ROOT__` at install time. `run_phase.py` now injects MEMORY.md into the Agent SDK system prompt dynamically, closing the context gap between interactive and autonomous sessions; path derived at runtime with no hardcoded user paths.

### Phase WF13 — Full Daily Pipeline Automation
Extended the launchd automation to full end-to-end intelligence delivery. `run_daily_pipeline.py` sequences all 6 post-market steps: fill import → LLM daily analysis (Agent SDK) → LLM weekly analysis (Agent SDK) → tomorrow's morning report (Agent SDK) → Telegram delivery of both reports. Schedule moved to 13:15 PST (15 minutes post-market close). Every weekday, LLM-written observations — chasing detection, discipline notes, verdict, action items — arrive in Telegram without any human interaction.

### Phase WF15 — Morning Report Weekend Skip Fix
Fixed the Monday morning Telegram gap: Friday's pipeline wrote Saturday filenames that the 06:15 send job never finds on Monday. One-line weekday check in `run_daily_pipeline.py` now uses `+3 days` on Friday to land on Monday. Zero regressions; WF-track only.

### Phase WF14 — Monthly P&L Table
Added an "All-Time Monthly P&L" section to `/monthly_analysis`: every month in the journal shown in chronological order with net P&L, current month marked with `←`. Reads from the same `trades_derived` source as the dashboard — values always consistent. Fail-open design: section omitted gracefully if journal is unavailable; rest of analysis unaffected.

### Phase A6 — Tagging, Rule Compliance & Decision Quality
Extended the trade model with 14 auto-computed classification tags using intraday bar data saved by A5. `tag_engine.py` computes auction state, setup type (ORB/ORB_trap/VWAP_reclaim/momentum/countertrend), location (range_high/range_low/vwap/breakout/extension/mid_range), market structure (trend/balance/compression/expansion), acceptance type, setup quality score (0–6), VWAP condition, entry type, decision quality, rule compliance (trade_allowed: oversize/chasing guards), and MAE/MFE from 1-min holding-period bars. Manual fields (`execution_quality`, `mistake_tag`) preserved via snapshot-before-clear — never overwritten by pipeline. Fail-open: missing bar files default all tags to empty. 53 new unit tests; 309 total passing.

### Phase WF16 — Session Forensic Analysis (Complete)
Delivered deep post-session forensic analysis beyond `/daily_analysis`. `scripts/session_forensic.py` computes intraday P&L timeline, hourly window breakdown, direction split with verdict, worst-5 trades with FIFO footnote, four rule simulations (stop-at-N, skip-OR, hard stops at -$300/-$500), and A6 tag summary with per-criterion setup quality breakdown. The `/session_forensic` slash command adds LLM-generated observations (2-3 sentences, ≤60 chars/line) adapted for Red/Green/Flat sessions. Pipeline auto-triggers forensic and appends to Telegram when |net_pnl| ≥ $200. 23 new unit tests; 332 total passing.

### Phase A7 — Analytics & Performance Intelligence (Complete)

Computed a historical edge table from 1,685 tagged trades (Mar 5 2026+). `scripts/compute_edge_table.py` groups all trades by tag combinations at depths 1–3 (marginals, pairs, curated WF17 triples), computes expectancy, win rate, 95% CI half-width, and assigns an edge_signal (POSITIVE_EDGE / NEGATIVE_EDGE / UNCERTAIN / NEUTRAL / INSUFFICIENT_DATA). Also computes time-of-day P&L (30-min buckets), daily compliance trend, and daily drawdown trend. Full A-track compliance: kill switch, 5 audit events, input snapshot, schema gate on `edge_table.schema.json`. `lookup_edge()` function exported as WF17 public interface — depth-fallback from 3→2→1 for live setup queries. 24 new tests; 357 total passing.

### Phase WF22-HF1 — Test Suite Hardening: OAuth Mock Gap Fix (Complete)

Fixed 7 environment-dependent test failures by patching `os.getenv` in affected tests; 434/434 pass.

### Phase WF22 — Alert Journal: Persistent Alert Storage and Replay (Complete)

Added `Alert` ORM model to `bars.db`; `setup_detector.py` now persists every fired alert
fail-open (daemon uptime not blocked). `replay_alerts.py` queries alerts + bars, simulates
5-bar exit P&L (100 shares), saves `artifacts/alert_replay/YYYY-MM-DD.md`. Step 2c in
`run_daily_pipeline.py` sends replay to Telegram. 22 new tests; System Architecture section
added to `context/project_status.md`. WF-track; full suite passes.

### Phase WF27 — Intraday P&L: MCP Tool + Telegram /status (Complete)

Added live intraday FIFO P&L via two channels: a 7th MCP tool (`get_intraday_pnl`) for
Claude queries on Mini, and a Telegram bot (`telegram_bot.py`) for phone-based `/status`
checks. Shared FIFO logic (`_compute_intraday_pnl()`) used by both. Kill-switch-aware,
CHAT_ID-filtered, launchd daemon. 17 new tests; 512 total pass.

### Phase WF26 — Log Timestamps: Remaining 21 Scripts (Complete)

Completed timestamp standardization across the full `scripts/` directory: 21 scripts updated with
`_log()` helpers. Every operator log line is now time-correlated system-wide. 456 tests pass.

### Phase WF25 — Log Timestamps: All Launchd-Managed Scripts (Complete)

Extended the `_log()` timestamp pattern to all four remaining launchd-managed scripts
(`run_daily_pipeline.py`, `journal_backup.py`, `send_morning_report.py`,
`run_autonomous_scheduler.py`). Uniform `[script_name] HH:MM:SS` format across all daemon logs.
456 tests pass.

### Phase WF24 — Setup Detector Logging Timestamps (Complete)

Added `_log()` helper to `setup_detector.py`; prepends `HH:MM:SS` timestamps to all 15 log
lines; error lines routed to stderr. `TestLogTimestamp` class (3 tests) added. 456 total pass.

### Phase WF23 — Autonomous Scheduler: Backlog-Driven Headless Phase Execution (Complete)

Eliminated the last manual trigger in the automation pipeline. `backlog_reader.py` selects
the next pending phase from `project_status.md`; `run_autonomous_scheduler.py` enforces kill-
switch-first policy then launches `run_phase.py --auto-pr`; `gh pr create` fires automatically
using `pr_draft.md`. launchd plist template schedules weekday 08:00 runs on Mac Mini. 19 new
tests; 453 total pass. Human role reduced to GitHub PR merge only.

### Phase WF21 — Claude Session Pre-flight Check for Pipeline (Complete)

Added pre-flight session check to `run_daily_pipeline.py`: `claude --version` runs via
`shutil.which` (expanded PATH for launchd) before any Agent SDK call. Session expiry triggers
immediate Telegram alert and clean exit 1 — eliminates silent mid-pipeline failures. Fail-open
on Telegram. WF-track; 412 tests pass.

### Phase WF20 — Journal Backup via rsync (Complete)

Added automated daily backup of `data/journal.xlsx` from Mac Mini (source of truth) to
MacBook via a launchd plist template firing at 1:30 PM PST Mon–Fri — 15 minutes after the
daily pipeline completes. Uses `rsync -av --delete`; zero Python changes (WF-track).

### Phase WF19 — Schwab OAuth Token Keepalive & Failure Alerting (Complete)

Eliminated silent OAuth expiry risk for the Schwab broker integration. Built a proactive
keepalive script that runs as step 0 of the daily pipeline, forcing daily token rotation
to continuously reset the 7-day refresh window. Added immediate Telegram alerting to all
three OAuth callers; `setup_detector` uses a module-level flag to alert exactly once per
daemon lifetime rather than on every failed poll. Pipeline integration is fail-open: API
failure does not abort analysis and report delivery. 8 new tests; 405 total passing.

### Phase WF18 — Failed Breakout Detection (Complete)

Extended real-time alerting with failed breakout (trap) detection. When a prior
`range_breakout` alert fires and price subsequently reverses back through the breakout
level, a `failed_breakout` alert fires in the opposite direction — identifying the trap.
Pattern the user actively trades; A7 edge data applies immediately via matching
`acceptance_type`. Dedup key distinct from original breakout to allow coexistence in
`recent_alerts`. 6 new tests; 396 total passing.

### Phase WF17 — Real-Time Setup Alerting (Complete)

Replaced the manual TOS screenshot → ChatGPT → checklist workflow with an autonomous polling daemon. `scripts/setup_detector.py` polls Schwab API every 60s during market hours (6:25–13:05 PST weekdays), detects 4 setup patterns (VWAP acceptance/rejection, range breakout, VWAP reclaim), looks up A7 edge data via `lookup_edge()`, and sends formatted Telegram push with TRADE / NO-TRADE / UNCERTAIN recommendation — even when charts are not open. Kill switch support. `--dry-run` mode. Also wired bar fetch + re-derive as fail-open steps 1.5/1.6 in `run_daily_pipeline.py`, permanently fixing silently-empty tag columns on every daily pipeline run. 34 new unit tests; 391 total passing.

### Hotfix WF17-HF2 — Setup Detector Caffeinate Fix (Complete)

Diagnosed 26–70 minute polling gaps caused by macOS idle sleep pausing `time.sleep()`. Fixed with `caffeinate -i` wrapper in launchd plist — Mac stays awake during market hours, daemon polls reliably every 60 seconds.

---

### Hotfix WF17-HF1 — Setup Detector Launchd & Timezone Fixes (Complete)

Fixed three live-day issues: stdout buffering (`PYTHONUNBUFFERED=1`), hardcoded UTC-8 offset replaced with `datetime.now()` for automatic PST/PDT handling, and launchd UTC fire time corrected from 14:25 to 13:25 (6:25 AM PDT).

---

### Phase A8 — SQLite Bar Migration (Complete)

Migrated 70+ JSON bar files (`artifacts/market_data/YYYY-MM-DD/SYMBOL_1min.json`) into SQLite
via SQLAlchemy ORM + Alembic. `tag_engine._load_bars()` now reads from SQLite first, falls back
to JSON — zero pipeline disruption. Migration script is idempotent (UniqueConstraint + INSERT OR
IGNORE). Full A-track compliance: kill switch, audit events (start/complete/schema gate), input
snapshot, schema-validated summary artifact. `backfill_bars.py` writes to SQLite + keeps JSON backup
on every new API fetch. 7 new tests; 412 total passing.

---

### Phase A9 — Intraday Fills Daemon (Complete)

Built `fills_daemon.py`, a market-hours polling daemon that fetches Schwab transactions every
60 seconds and persists fills to a new `intraday_fills` SQLite table — without touching
`journal.xlsx` during the trading session (eliminates file-lock risk). Full A-track compliance:
kill switch at entry + per-cycle, JSON schema gate (`schemas/schwab_transactions.json` — first
schema in repo) that fails-open at poll-cycle level, input snapshot saved before mapping.
Idempotent upsert on `external_trade_id`. Alembic migration adds table to `bars.db`.
14 new tests; 470 total passing.

---

## Recent Delivery

- **A10 — MCP Server for Journal Workbook (COMPLETE):** Deployed `journal_mcp_server.py` on Mac Mini — Claude Code queries live fills, trades, bars, and edge data directly in conversation via 6 MCP tools. Kill-switch-aware; all timestamps in Pacific time; full audit trail.
- **A11 — Journal SQLite Migration (COMPLETE):** Migrated fills and trades from journal.xlsx to SQLite (`bars.db`) via SQLAlchemy ORM + Alembic. Dual-write pipeline keeps xlsx intact during transition; SQLite-first readers with xlsx fallback. Manual field preservation (execution_quality, mistake_tag) via snapshot-delete-insert-restore. Added `get_fills`, `get_trades`, `get_summary` MCP tools. 546 tests passing.
- **A8-HF1 — schwab_fetch_bars Direct Bar Table Write (COMPLETE):** Fixed silent pipeline failure: `schwab_fetch_bars.py` saved bars to JSON only; `backfill_bars.py` skipped dates with no trades; `compute_levels.py` failed with "no bars." Added `_write_bars_to_db()` to write bars directly to SQLite on every fetch, with duplicate-safe IntegrityError handling.
- **WF34-HF3 — journal_backup launchd Fix (COMPLETE):** Resolved persistent launchd failure through three-cause diagnosis: (1) XML comment inside plist `<dict>` silently rejected by launchd runtime parser despite plutil passing; (2) `com.apple.macl` TCC attribute on old log files blocked launchd stdout/stderr; (3) fast exit (<10s) triggered EX_CONFIG throttle — fixed with `time.sleep(15)`.
- **WF32-HF1 — Trade Plan API Key Isolation (COMPLETE):** Diagnosed $10.15 in unexpected API charges caused by `ANTHROPIC_API_KEY` in Mini's `.env` being picked up by `run_phase.py`'s Agent SDK, overriding Claude Code subscription auth. Fixed by renaming the env var in `generate_trade_plan.py` to `TRADE_PLAN_API_KEY` — `run_phase.py` no longer finds the key and uses subscription (free).
- **WF34-HF2 — journal_backup ThrottleInterval (COMPLETE):** Diagnosed and fixed `journal_backup` launchd job silently stopping after 3 runs. Root cause: launchd's default throttle marks short-lived jobs EX_CONFIG and stops firing them. Fixed with `ThrottleInterval=0` in plist template.
- **WF34-HF1 — fills_daemon KeepAlive (COMPLETE):** Fixed silent data loss caused by `fills_daemon` not restarting after mid-session crash. Added `KeepAlive` with `SuccessfulExit=false` to plist template — launchd now restarts on crash but not on clean market-close exit. Also corrected hardcoded `/Users/raheem` paths to `/Users/rmac`.
- **WF34 — Plan-Zone Alert Monitor (COMPLETE):** Closed the final alerting gap in the WF31→WF32→WF34 pipeline. `plan_monitor.py` daemon polls Schwab every 60s during market hours (6:30 AM–1:00 PM PST), loads today's Claude-generated trade plan from `trade_plans` DB (eod > premarket preference), and fires ranked Telegram alerts (🎯 PRIMARY / 🔶 SECONDARY / 🔹 TERTIARY) when price enters a WF32 setup zone (±0.3% buffer). One alert per setup per session; kill switch at startup + each cycle; clean exit at 1:00 PM PST. Includes DST-correct timezone handling (`datetime.now(ZoneInfo("America/New_York"))`) and permanent fix for recurring `journal_backup` SSH auth failures (`IdentitiesOnly=yes`). 26 new tests; 751 total passing.
- **WF33 — Backtesting Framework (COMPLETE):** Built repeatable strategy validation tooling before WF34 live deployment. `backtest_levels.py` simulates trades at detected price zones (room-based direction logic, configurable target/stop/proximity/min-room). `backtest_trade_plan.py` simulates against actual Claude-generated setup zones (PRIMARY → SECONDARY → TERTIARY priority; min-room filter on |target_1 - entry|). Core simulation helpers (`pick_direction`, `find_zone_touch`, `simulate_trade`, `compute_stats`) are pure functions — 30 new unit tests with zero DB calls. Summary includes total P&L, win rate, expectancy, max drawdown, consecutive losses. Timestamped artifact output to `artifacts/backtest/`. 712 tests passing.
- **WF32 — AI Trade Plan Generation (COMPLETE):** Replaced manual ChatGPT chart submission with a fully automated pipeline. `generate_trade_plan.py` reads WF31 levels and market state signals, calls Claude Haiku API, validates against strict JSON schema (Fade/Pullback enforced; schema embeds explicit field names to prevent Claude output drift), writes to trade_plans table with raw_claude_response audit trail, sends Telegram. Fail-closed at every stage. Additional fixes: `schwab_fetch_bars` now auto-scheduled (6:10 AM + 1:00 PM PT) with intraday_fills-first symbol lookup; `journal_backup` corrected to run on MacBook only with bars.db excluded; `compute_edge_table` added to daily pipeline after replay ensuring pattern_edge.json stays current. 682 tests passing.
- **WF31 — Level Detection Engine (COMPLETE):** Algorithmically eliminated manual chart reading for level identification. `compute_levels.py` detects PDH/PDL/PDC, swing highs/lows, multi-touch zone clusters (±0.15%), VWAP, and round numbers; scores by significance; flags chop zones (is_tradeable=False); DST-aware session filtering (fixed UTC-8 storage + zoneinfo conversion). Gate 2 added to setup_detector: alerts only proceed if price is within a qualifying level zone (significance≥2). UNCERTAIN alerts stored silently — no Telegram noise. Every Telegram alert = actionable TRADE. PDL/PDC combined label when close at session extreme preserves market context for WF32. 641 tests passing.
- **WF30 — Alert Outcome Feedback Loop (COMPLETE):** Closed the feedback loop between alert replay outcomes and the A7 edge engine, unblocking A12 automated trading. Added 4 nullable outcome columns to `Alert` model + Alembic migration; `replay_alerts.py` persists results to DB (idempotent, `--backfill` for 90 historical alerts); `compute_pattern_edge()` groups by pattern_type + direction with MIN_SAMPLE=15 guard; `setup_detector` checks pattern edge before tag-based edge (fail-open). 21 new tests; 573 total. WF-track.
- **WF29 — Journal Integrity Check (COMPLETE):** Daily automated verification that bars.db (SQLite) and journal.xlsx stay in sync during the A11 dual-write transition. Five checks: fill count, trade count, pipeline error scan, manual field preservation, and P&L delta between `get_summary` and the xlsx dashboard. Telegram report delivered at 1:45 PM PST daily via launchd. WF-track.

## Future Roadmap
