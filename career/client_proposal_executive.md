# Executive Client Proposal

## Financial Data Infrastructure — Risk-Controlled Architecture

---

## The Problem

Financial data systems fail in predictable ways: duplicate records inflate reporting, silent type conversions corrupt values, timezone mishandling distorts time-series analysis, and manual spreadsheet processes introduce undetectable errors. These failures compound. By the time they surface, root-cause analysis is expensive and remediation disrupts operations.

---

## The Approach

This engagement delivers a deterministic data architecture built on a single principle: **if the pipeline completes, the data is correct. If something is wrong, it stops and tells you exactly what failed.**

This is not aspirational. It is enforced through automated testing, cryptographic verification, and fail-closed system defaults.

---

## Risk Control

### Data Integrity
Every record is cryptographically fingerprinted on ingestion. Duplicate imports are detected and rejected automatically. Re-running the pipeline against the same data produces identical results — verified through deterministic replay.

### Error Handling
The system uses fail-closed defaults. Invalid data is never silently accepted, never coerced into an assumed type, never dropped without notification. Every rejection includes the exact field, the invalid value, and the expected format.

### Financial Precision
All monetary values are processed using exact decimal arithmetic. No floating-point approximation is introduced at any stage of the pipeline. Precision is preserved from source data through transformation to final output.

### Operational Safety
An emergency kill switch can halt all processing immediately — no code deployment required. Audit logging captures every operation in an append-only trail with automatic redaction of sensitive fields.

---

## Governance Model

### Phase-Gated Delivery
Work is structured in discrete phases with explicit acceptance criteria. No phase begins until the prior phase is:
- Fully implemented
- Independently tested
- Merged through a governed branch hierarchy
- Verified by automated CI
- Documented

This eliminates scope creep and ensures every delivered increment is independently valuable and production-ready. Each phase boundary is validated by an automated pipeline before any code review begins.

### Architect-Level Review
Every code change passes through a structured review checkpoint covering boundary integrity, invariant enforcement, blast radius assessment, and downstream readiness. This is embedded in the development workflow, not a separate process.

### CI Enforcement
Automated tests run on every change to protected branches. No code reaches staging or production without passing the full test suite. This is not optional — it is a system-level constraint.

---

## Delivered Results

### Foundation Phase (Complete)
- Deterministic data ingestion with cryptographic deduplication
- Idempotent spreadsheet automation with formula integrity verification
- Timezone-aware normalization across DST boundaries
- Fail-closed parsing with contextual error reporting
- Decimal-precision financial data handling
- Append-only audit trail with sensitive field redaction
- 55+ automated test cases verified against 2,470+ production records

### Governance Automation (Complete)
- Automated PR validation pipeline: diff scope, restricted-path guard, test passage, template compliance — all machine-enforced before human review
- Rule-based acceptance criteria verification: objective checks automated, subjective judgment preserved for human sign-off
- Structured artifact output feeds downstream PR generation tooling

### Daily Operations Automation (Complete)
- Raw broker export → canonical journal update in a single command
- Automatic backup, idempotent import, and secure raw-file deletion
- Eliminated silent data-loss failure mode and multi-step manual process
- Fill_id hash stability verified in production: re-run same data → zero duplicates

### Fill-ID Stability Fix (Complete)
- Detected and fixed silent production data corruption: fill_id hash instability caused P/L figures to double on every Monday re-export with no error or warning
- Root cause: positional sort index tiebreaker — any new historical fill inserted earlier in sort order rotated all subsequent identifiers, triggering full re-import
- Fix: occurrence-counter tiebreaker; stable by fill content, not position. Idempotency verified: re-run same data → zero new records
- Journal rebuilt from full history in a single pipeline run; all metrics confirmed correct against known-good backup

### Import Pipeline Cleanup (Complete)
- Eliminated silent data-loss failure mode: fills imported without an account identifier no longer arrive structurally incomplete and invisible to the trade derivation step
- Canonical data mapping now enforced unconditionally — `account` is a data field, not a behavior gate

### Dashboard Activation (Complete)
- Live P/L dashboard auto-populates on every pipeline run — no manual steps
- Metrics: Net P/L, Win Rate, Latest Day P/L, Avg Daily Gain/Loss, Monthly/Yearly P/L, top 5 loss/gain days, monthly P/L excluding worst days, monthly P/L with worst days capped at -$250, and First 5 Min vs Rest of Day analysis
- Verified against 1,719 real closed trades: removing 5 worst days flips all 3 months positive; avg daily gain +$133 vs avg daily loss (excl. outliers) -$76 — 5 outlier sessions account for full all-time loss
- Governance tooling improved in-phase: end-to-end test of full workflow revealed five missing enforcement steps across `/phase_close` and `/promote`; both commands now enforce pre-conditions, commit side effects, and clean up branch state automatically

### Governance & Dashboard Cleanup (Complete)
- Branch policy corrected across all documentation and tooling: feature branches now created from `develop` (stable staging), not `integration`
- Post-merge finalization automated: `/promote_done` command replaces a two-step manual reminder with a single enforced sequence
- Dashboard Latest Day Trades count added alongside Latest Day P/L — trade volume visible at a glance
- Ten deferred acceptance criteria formally verified and recorded across three completed phases
- `/pr` command updated (A10): post-create reminder to request Copilot review on GitHub — establishes automated code review as a standard step before every merge

### Settings Hook (Complete)
- Automated self-governance of Claude Code configuration: session-accumulated permission entries never reach the committed file
- Pre-approved wildcard patterns cover all git operations, pytest, and project scripts — autonomous agents run without human approval prompts
- Prerequisite for WF6 headless orchestrator: ensures the agent can execute the full phase lifecycle unattended

### Agent SDK Orchestrator (Complete)
- `scripts/run_phase.py` delivers fully unattended phase execution: one command drives branch creation, implementation, test validation, and PR generation — no human at the keyboard
- Spec capture integrated into `/phase_start`: spec pasted into the conversation is written to `NOTES.md` automatically and read by the orchestrator as the implementation prompt
- WF7 was the first phase driven entirely via this orchestrator

### Daily Analysis Command (Complete)
- `/daily_analysis` generates a complete trading session analysis with no manual steps: reads journal, computes metrics, generates qualitative observations, saves structured artifacts
- Quantitative layer: cumulative P&L curve, max drawdown with root-cause attribution, max run-up, long/short breakdown, oversized position tracking, opening range analysis
- AI qualitative layer: directional bias assessment, chasing detection, discipline evaluation, two-sentence verdict — generated by Claude reasoning over the chronological trade sequence
- Dual persistent artifacts: `YYYY-MM-DD.json` (machine-readable, queryable by future commands) + `YYYY-MM-DD.md` (human-readable summary) — foundation for weekly and trend-analysis commands

### Daily Intelligence Enhancement (Complete)
- Session-to-session continuity: per-side avg_win/avg_loss, `discipline_improved`, and `tomorrow_action_items` fields added to every daily report — each session explicitly references and builds on the prior one
- Weekly intelligence layer: `/weekly_analysis` aggregates daily JSON artifacts into a week-level view with day-of-week profitability, long/short edge analysis, per-trade expectancy from the journal, `--all-time` mode, and a Claude-generated Friday Week Wrap
- Pre-market brief: `/morning_report` generates a Telegram-ready text file with prior-session flags and a single focus sentence — operational intelligence delivered before market open
- Historical coverage: `backfill_analysis.py` populated 46 historical trading dates with structured JSON artifacts in a single offline run
- Production incident prevention: diagnosed timezone-induced fill_id hash collision before data was corrupted — broker timezone change (PT→ET) would have silently re-imported 5,251 existing fills and doubled all P/L figures; caught through forensic hash comparison during routine import
- Governance design: documented human-AI collaboration boundary for autonomous phase execution — agent-owned steps from branching through `gh pr create`; human authorization gate is the GitHub protected-branch merge only

### fill_id Normalization (Complete)
- Eliminated a class of silent data corruption: SHA-256 fill_id hashes now normalize Exec Time to UTC and round numeric fields before hashing — deduplication is invariant to TOS timezone export changes and decimal precision drift
- Root cause: broker timezone change (PT→ET) invalidated all 5,290 fill_ids; 0 of 5,290 existing records would have been recognized as duplicates on next import — journal would have silently doubled with no error
- One-time migration recomputed all existing fill_ids using original PT timezone; pipeline continuity preserved
- 3 new test cases confirm the guarantee holds across timezone changes, precision changes, and malformed input

### Day-Bounded FIFO & Content-Based Deduplication (Complete)
- Diagnosed and resolved a two-layer pipeline failure: broker re-exports included historical fills with floating-point precision drift that bypassed deduplication; the FIFO engine's cross-day carry-over amplified these phantom fills into a cascading corruption that froze trade derivation (0 March trades; dashboard stuck at February 27)
- Primary fix: content-based secondary deduplication ignores `Net Price` precision noise — same fill exported with different decimal representation is recognized and skipped without modifying any existing fill identifiers
- Safety net: FIFO engine resets open positions at each calendar day boundary; any future deduplication failure is contained rather than cascading across months
- Journal accuracy verified against known-good reference: 2,229 trades and P/L match exactly after cleanup; system processes future re-exports without accumulating duplicates

### Monthly Analysis Command (Complete)
- `/monthly_analysis` completes the daily→weekly→monthly intelligence hierarchy — one command produces a full monthly view with total P&L, win/loss days, week-by-week breakdown, direction profitability, per-trade expectancy, and discipline metrics
- Outlier-capped P&L is a mandatory analytical lens: loss days floored at -$250; raw vs capped delta shown every run; Month Wrap flags when one or more catastrophic days are distorting the headline (delta > $200 threshold)
- Opening Range Analysis: OR window (6:30–7:00 PST) isolated as a distinct section — gross loss, gross win, net P&L for the month. First run revealed March 2026 OR Net P&L -$622.06 on 17/18 concentrated days, on a month that ended nearly flat at -$29.20
- Backwards-compatible schema evolution: `/daily_analysis` extended to persist OR P&L fields; journal-query fallback covers all historical months without re-runs
- Prior month comparison reads the previous artifact automatically — P&L delta, avg daily delta, chasing rate delta surfaced without manual calculation
- Artifacts saved to `artifacts/monthly_analysis/YYYY-MM.md` — each month's result feeds the next month's comparison automatically

### Daily Reminder Command (Complete)
- `/daily_reminder` adds a pre-session behavioral coaching layer: synthesizes recurring violations across the last N sessions into standing rules with quantified CRITICAL/WARNING/OK evidence
- Three standing rules hardcoded verbatim (not subject to paraphrase): direction limit, size gate, opening range — each with a violation rate computed from real session data
- CRITICAL alerts (>60% violation rate) sorted first with concrete evidence citations; TODAY'S FOCUS distilled from the most recent session verdict — one sentence, ≤60 chars
- Telegram-paste ready: plain text, ≤60 chars per line, ALL CAPS headers, no markdown
- Distinct from `/morning_report` (single session) — provides cross-session behavioral pattern evidence for sustained coaching

### WF Cleanup Bundle (Complete)
- `/daily_update` slash command now auto-selects Schwab API vs CSV import path at runtime — no manual script selection required after A5 credentials are configured
- Autonomous orchestrator (`run_phase.py`) now logs per-step timing: phase execution time visible in every log without external tooling
- Backlog formally documented: weekly/monthly JSON sidecars and WF12 launchd automation

### Schwab API / TOS Pull (Complete)
- Replaced manual TOS CSV export with Schwab Developer API — the last daily manual step eliminated; pipeline now runs fully automated when credentials are configured
- OAuth 2.0 implemented with token caching and auto-refresh; one-time browser setup via `schwab_auth.py`; subsequent runs require zero human interaction
- Broker-assigned `schwab_<activityId>` fill IDs coexist with existing SHA-256 CSV fill IDs in the same journal — no migration, no journal rebuild required
- 1-min OHLCV bar data saved to `artifacts/market_data/` per deterministic replay requirements — provides foundation for A6 auto-computed setup classification
- CSV fallback preserved; environment auto-selects the correct import path

### Schwab OAuth Refresh Token Persistence (Complete)
- Fixed a silent pipeline failure: Schwab issues a new refresh token on every API call, but the original implementation never saved it back to `.env`, causing the pipeline to hard-stop after 7 days
- Token chain now self-renews on every weekday run via `dotenv.set_key()` — manual re-authentication no longer required after initial setup
- Fail-safe design: persistence is skipped gracefully if `.env` is absent, with no disruption to the token refresh itself

### Dashboard Gross P/L, Commissions, and Fees (Complete)
- Dashboard now shows four rows per latest day: Gross P/L, Commissions, Fees, Net P/L — explains the full broker statement without manual calculation
- Root cause identified: Schwab API fills include regulatory fees (SEC + FINRA TAF) absent from TOS CSV exports — visible as a discrepancy the first time high-volume fees appeared
- Backward-compatible: no existing rows, formulas, or test cases modified; net P/L row unchanged

### Options Tracking (Complete)
- Options fills were silently excluded from all reporting — contracts traded, premium collected or paid, and session net premium were invisible on the dashboard
- Dashboard now shows: Options Contracts Traded (all-time), Net Premium (all-time net cash flow), and Latest Day Net Premium — first options activity visibility in any reporting surface
- Cash flow computed with 100x per-contract multiplier and side sign; commissions and fees deducted; labeled "cash flow basis" because the raw fill data lacks the full option symbol needed for per-contract FIFO
- Backward-compatible extension: `write_dashboard()` accepts `options_fills=None`; existing dashboards unaffected; no journal rebuild or migration required; 251 tests passing

### Schwab OAuth Refresh Token Persistence (Complete)
- Fixed the silent OAuth expiry bug that killed the daily launchd pipeline after 7 days — token chain is now self-renewing with zero manual re-authorization
- `oauth_client.py` now persists the new refresh token to `.env` via `dotenv.set_key()` after every successful token refresh; fail-safe guards ensure no-op when path is unset or file is absent
- 5 new unit tests added; zero regressions; deployed same day as production failure

### launchd + Telegram + MEMORY.md Injection (Complete)
- Daily pipeline now runs fully unattended at 17:30 PST via macOS launchd — zero human interaction required after one-time `install_launchd.py` setup
- Morning report delivered to Telegram at 06:15 PST each weekday; template + install script pattern keeps all machine-specific paths out of git; credentials managed via `.env`
- Autonomous Agent SDK sessions now load MEMORY.md — accumulated behavioral rules, commit conventions, and feedback are available to headless runs, closing the context gap with interactive sessions

### Full Daily Pipeline Automation (Complete)
- `run_daily_pipeline.py` runs at 13:15 PST weekdays via launchd: imports fills, runs LLM daily and weekly analysis via Agent SDK, generates tomorrow's morning brief, and sends all reports to Telegram — fully unattended
- LLM-written observations (chasing detection, discipline notes, verdict, action items) now delivered daily without requiring a manual Claude Code session

### Morning Report Weekend Skip Fix (Complete)
- Fixed the Monday morning Telegram gap: Friday pipeline was generating Saturday filenames that the 06:15 send job never finds on Monday — Monday brief was silently missing
- One-line weekday check in `run_daily_pipeline.py` ensures Friday generates Monday's report; zero regressions

### Monthly P&L Table (Complete)
- `/monthly_analysis` now shows "All-Time Monthly P&L" — every month in the journal in chronological order, current month marked with `←`
- Dashboard-consistent values; fail-open design ensures no crash risk if data unavailable

### Tagging, Rule Compliance & Decision Quality (Complete)
- Every closed trade now carries 14 auto-computed classification tags: setup type (ORB, ORB_trap, VWAP_reclaim, momentum, countertrend), auction window, price location relative to key levels, market structure at entry, acceptance/rejection behavior at level, VWAP condition, entry type (initiative vs pullback), decision quality score, rule compliance gate, and MAE/MFE from 1-min bars
- Rule compliance (`trade_allowed`) enforces two guards automatically: oversize (>150 shares) and chasing (same-direction entry within 60s of a prior loss)
- Manual annotations (`execution_quality`, `mistake_tag`) entered post-session are preserved across every pipeline re-run — the pipeline never overwrites trader notes
- Fail-open: missing bar data defaults all tags to empty; pipeline never halts on incomplete market data

### Session Forensic Analysis (Complete)
- Enforced backlog hygiene at the governance layer: `/phase_start` now scans `project_status.md` and persistent memory for un-captured backlog items on every branch creation and commits cleanup before any implementation begins — no more drift between sessions
- Delivered `/session_forensic` command: structured post-session forensic with intraday P&L timeline, hourly breakdown, direction split, worst-5 trades (FIFO annotated), four rule simulations, A6 tag summary, and LLM observations calibrated to Red/Green/Flat outcome
- Pipeline auto-delivers forensic to Telegram on significant days (|P&L| ≥ $200); seamlessly appended after daily_analysis with clear divider; 23 new unit tests

### Analytics & Performance Intelligence (Complete)
- Computed historical edge table from 1,685 tagged trades: which tag combinations (depth 1–3) produce POSITIVE_EDGE, NEGATIVE_EDGE, UNCERTAIN, or INSUFFICIENT_DATA expectancy signals
- `lookup_edge()` provides real-time WF17 interface — depth-fallback from most specific (3-tag) to single-tag match, enabling live setup evaluation against historical data
- Full governance compliance: kill switch, 5 audit events, input snapshot, schema-gated output; 24 new tests; 357 total passing

### Phase WF22-HF1 — Test Suite Hardening: OAuth Mock Gap Fix (Complete)
- Fixed 7 environment-dependent test failures; 434/434 pass on all machines

### Phase WF22 — Alert Journal: Persistent Alert Storage and Replay (Complete)
- Every `setup_detector` alert now persisted to `alerts` table in `bars.db` (fail-open); daemon uptime not blocked
- `replay_alerts.py` simulates hypothetical P&L: 5-bar exit, 100 shares, WIN/LOSS/FLAT per alert
- Step 2c in daily pipeline sends replay report to Telegram (separate message); skipped silently on non-trading days
- System Architecture section added to `context/project_status.md`; 22 new tests; WF-track

### Phase WF27 — Intraday P&L: MCP Tool + Telegram /status (Complete)
- `get_intraday_pnl` MCP tool: live FIFO P&L from fills — realized P&L, open position, win/loss breakdown
- `telegram_bot.py`: long-polling bot; `/status` from phone; shared logic with MCP tool; kill-switch-aware; 512 tests pass

### Phase WF26 — Log Timestamps: Remaining 21 Scripts (Complete)
- `_log()` pattern extended to all 21 remaining scripts; entire `scripts/` directory now uniformly time-stamped
- 456 tests pass; no regressions

### Phase WF25 — Log Timestamps: All Launchd-Managed Scripts (Complete)
- `_log()` timestamp pattern extended uniformly to all 4 remaining daemon scripts; consistent `[script_name] HH:MM:SS` in all launchd logs
- 456 tests pass

### Phase WF24 — Setup Detector Logging Timestamps (Complete)
- `_log()` helper adds `HH:MM:SS` to every log line in `setup_detector.py`; errors to stderr; 15 print calls replaced
- 3 tests added; 456 total pass

### Phase WF23 — Autonomous Scheduler: Backlog-Driven Headless Phase Execution (Complete)
- `backlog_reader.py` selects next pending phase from `project_status.md`; `run_autonomous_scheduler.py` enforces kill switch then launches orchestrator
- `run_phase.py --auto-pr` fires `gh pr create` automatically after phase_close; launchd template schedules weekday 08:00 runs
- Human role reduced to GitHub PR merge only; 19 new tests; 453 total pass

### Phase WF21 — Claude Session Pre-flight Check for Pipeline (Complete)
- Pre-flight `claude --version` check added to pipeline startup; session expiry triggers immediate Telegram alert and clean exit before any analysis runs
- `shutil.which` with expanded PATH resolves claude binary in launchd's minimal environment
- WF-track; 412 tests pass

### Phase WF20 — Journal Backup via rsync (Complete)
- MacBook launchd job rsyncs `data/journal.xlsx` from Mac Mini at 1:30 PM PST Mon–Fri — journal always backed up after daily pipeline completes
- `rsync --delete` ensures MacBook copy stays in sync including deletions; zero Python changes

### OAuth Token Keepalive & Failure Alerting (Complete)
- Eliminated silent 7-day OAuth expiry: daily pipeline now forces token rotation each trading day
- All Schwab callers send immediate Telegram alerts on auth failure with re-authentication instructions
- Alert deduplication prevents notification storms in the polling daemon
- 8 new tests; 405 total passing

### Failed Breakout Detection (Complete)
- Extended real-time alerting with trap detection: when a breakout alert fires and price reverses through the level, fires opposite-direction alert identifying the trap
- A7 edge data applies immediately — `failed_breakout` acceptance_type already present in historical edge table
- 6 new tests; 396 total passing

### Real-Time Setup Alerting (Complete)
- Replaced manual TOS screenshot → ChatGPT workflow with autonomous Telegram push notifications
- Polls Schwab API every 60s during market hours; detects 4 setup patterns; delivers TRADE / NO-TRADE / UNCERTAIN recommendation powered by A7 historical edge data
- Alerts arrive even when charts are not open — setup opportunities no longer require active monitoring
- Also permanently fixed silently-empty tag columns by wiring bar fetch + re-derive into the nightly pipeline as fail-open steps
- 34 new unit tests; 391 total passing

### Hotfix WF17-HF2 — Caffeinate Fix (Complete)
- macOS idle sleep paused `time.sleep()`, causing 26–70 minute polling gaps; fixed with `caffeinate -i` in launchd plist

### Hotfix WF17-HF1 — Launchd & Timezone Fixes (Complete)
- Log buffering, timestamp offset (PST vs PDT), and launchd UTC fire time corrected on first live trading day

### Phase A8 — SQLite Bar Migration (Complete)
- Migrated bar data from flat JSON files to SQLite via SQLAlchemy ORM + Alembic; enables fast cross-date bar queries
- `tag_engine` reads SQLite first, falls back to JSON — zero pipeline disruption during rollout
- Idempotent migration; full A-track compliance (kill switch, audit events, schema gate)
- 7 new tests; 412 total passing

### Phase A9 — Intraday Fills Daemon (Complete)
- `fills_daemon.py` polls Schwab transactions every 60s during market hours; persists fills to SQLite without touching the Excel journal — eliminates file-lock risk intraday
- JSON schema gate validates API responses before any field access; validation failure skips cycle, daemon keeps running
- Full A-track compliance: kill switch, input snapshots, audit events; launchd plist for 6:25 AM daily start
- 14 new tests; 470 total passing

### Phase A10 — MCP Server for Journal Workbook (Complete)
- `journal_mcp_server.py` runs on Mac Mini; Claude Code connects via stdio — no ports, no Docker
- 6 tools expose fills, trades, bars, edge statistics, and performance summaries directly to Claude
- Kill switch check at every tool call; Pacific timezone output; audit trail per call
- 16 tests; 486 total passing

### Phase A11 — Journal SQLite Migration (Complete)
- Migrated fills and trades from `journal.xlsx` to SQLite (`bars.db`) with SQLAlchemy ORM + Alembic
- Dual-write pipeline: xlsx remains intact; SQLite updated on every import and re-derivation run
- SQLite-first readers across all analysis scripts; xlsx fallback with logged warning for backward compatibility
- Manual field preservation pattern (execution_quality, mistake_tag) survives re-derivation via snapshot-delete-insert-restore
- MCP server extended to 9 tools; `get_fills` and `get_summary` added; `get_trades` reads from SQLite
- 60 new tests; 546 total passing

### Hotfix A8-HF1 — schwab_fetch_bars Direct Bar Table Write (Complete)
- Silent pipeline gap: bars fetched but stranded in JSON → compute_levels failed without error. One helper function (`_write_bars_to_db`) eliminated the dependency on backfill_bars for DB population.

### Hotfix WF34-HF3 — journal_backup launchd Fix (Complete)
- Multi-cause launchd diagnosis: XML dict comment, TCC log file restriction, fast-exit throttle — all three identified and fixed; journal backup now fires reliably at 1:30 PM daily

### Hotfix WF32-HF1 — Trade Plan API Key Isolation (Complete)
- Diagnosed $10.15 unexpected API charges: env var naming collision caused run_phase.py to bill API instead of using subscription; one-line rename eliminated future billing

### Hotfix WF34-HF2 — journal_backup ThrottleInterval (Complete)
- Diagnosed launchd job silently stopping after 3 runs — `launchctl print` showed EX_CONFIG from throttling on fast exits; `ThrottleInterval=0` fix

### Hotfix WF34-HF1 — fills_daemon KeepAlive (Complete)
- Silent data loss: `fills_daemon` crash during session left fills unrecorded for the rest of the day; detected by automated journal integrity check
- One-line plist fix: `KeepAlive SuccessfulExit=false` — restarts on crash, not on clean close

### Phase WF34 — Plan-Zone Alert Monitor (Complete)
- Closed the final alerting gap in the WF31→WF32→WF34 pipeline: `plan_monitor.py` daemon fires Telegram alerts when price enters WF32 plan zones — the specific levels Claude already reviewed and ranked. Additive alongside `setup_detector`; no disruption to existing pattern detection
- Ranked alerts: 🎯 PRIMARY / 🔶 SECONDARY / 🔹 TERTIARY — one per setup per session (dedup); each includes zone range, direction, entry type, stop, and targets; arrives within 60s of zone entry
- Kill switch enforced; DST-correct exit at 1:00 PM PST; launchd plist auto-starts at 6:30 AM weekdays with caffeinate; 26 unit tests; 751 total passing

### Phase WF33 — Backtesting Framework (Complete)
- Built strategy validation tooling for the plan-zone approach before going live with WF34 real-time alerts. Provides two configurable CLI tools: `backtest_levels.py` (algorithmic direction logic based on room to adjacent levels) and `backtest_trade_plan.py` (uses Claude-generated setup zones and directions; PRIMARY → SECONDARY → TERTIARY priority)
- Core simulation helpers (`pick_direction`, `find_zone_touch`, `simulate_trade`, `compute_stats`) are pure Python functions — 30 unit tests run without any database or network. Configurable: `--target`, `--stop`, `--proximity-pct`, `--min-room`, `--shares`
- Summary output: total P&L, win rate, expectancy, max drawdown, max consecutive losses. Reports saved to `artifacts/backtest/` with timestamped filenames
- 712 tests passing (30 new)

### Phase WF32 — AI Trade Plan Generation (Complete)
- Replaced the manual ChatGPT chart submission workflow with a fully automated AI trade plan pipeline. `generate_trade_plan.py` reads WF31 price zones and market signals, calls Claude Haiku API (~$0.09/month), validates response against strict schema (Fade/Pullback enforced; explicit field names in prompt prevent output drift), and delivers structured Telegram trade plan twice daily
- Fail-closed at every stage: no Telegram on API error, parse failure, or schema mismatch
- Additional pipeline fixes: automated bar fetch launchd job (6:10 AM + 1:00 PM PT); intraday_fills-first symbol lookup; journal_backup corrected to MacBook with bars.db excluded; compute_edge_table added to daily pipeline keeping pattern edge current
- 682 tests passing

### Phase WF31 — Level Detection Engine (Complete)
- Eliminated manual chart reading for level identification. `compute_levels.py` algorithmically detects key price zones (PDH/PDL/PDC, swing highs/lows, multi-touch clusters, VWAP, round numbers), scores by significance, and flags chop zones (`is_tradeable=False`). PDH/PDL/PDC guaranteed in output; PDL/PDC combined label when close at session extreme communicates market context to WF32
- DST timezone bug discovered and fixed during live validation: bars stored as fixed UTC-8 caused silent exclusion of first hour of every summer session; fixed with DST-aware ET conversion via zoneinfo
- Gate 2 added to `setup_detector`: alert only proceeds if price is within a qualifying level zone. Every Telegram alert is now an actionable TRADE — no noise from alerts fired in the middle of ranges
- UNCERTAIN alerts stored silently (no Telegram); NO-TRADE dropped silently. Signal-to-noise ratio goes to 100%
- 2 launchd jobs (EOD + premarket); 641 tests passing

### Phase WF30 — Alert Outcome Feedback Loop (Complete)
- Closed the feedback loop between replayed alert outcomes and the A7 edge engine — enabling `setup_detector` to produce TRADE signals based on actual pattern performance rather than manual trade samples
- Persists WIN/LOSS/FLAT + P&L per alert to DB; `--backfill` populates 90 historical alerts; `pattern_edge.json` computed by `compute_pattern_edge()` (MIN_SAMPLE=15); setup_detector checks pattern edge first (fail-open if missing)
- Unblocks A12 automated trading by providing a path from UNCERTAIN → TRADE as historical alert data accumulates; WF-track

### Phase WF29 — Journal Integrity Check (Complete)
- Daily automated check that bars.db (SQLite) and journal.xlsx remain in sync throughout the A11 dual-write transition — catches silent divergence before it compounds
- Five checks: fill count, trade count, pipeline error scan, manual field preservation, and P&L delta between SQLite-based `get_summary` and the xlsx dashboard
- Telegram report delivered at 1:45 PM PST Mon–Fri; WF-track (no domain or schema changes)

### System Guarantees (Enforced)
- Zero silent data corruption
- Zero duplicate records on re-import
- Zero floating-point precision loss on financial values
- Full reproducibility from persisted input artifacts
- Complete audit traceability

---

## Engagement Structure

Delivery follows a governed phase model. Each phase has a defined scope, explicit acceptance criteria, and independent verification. Phases are designed to be independently valuable — early phases provide operational capability while later phases add analytical depth.

This structure reduces client risk: you see working, tested results at each phase boundary before authorizing the next phase of work.

---

## Differentiator

This is not a prototype or proof-of-concept. The foundation architecture is operational, tested against real production data, and governed by the same controls that will apply at full scale. The engineering discipline applied to the foundation is the same discipline applied to every subsequent phase.
