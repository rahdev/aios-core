# Client Proposal — Technical

## Deterministic Financial Data Architecture

---

## What This Architecture Delivers

This system was designed to solve a specific class of problem: financial data pipelines that must be **correct, reproducible, and auditable** — with zero tolerance for silent data corruption.

Two foundation phases have been delivered and are operational.

---

## Delivered Capabilities

### No Duplicate Records — Ever

Every data record is assigned a cryptographic identifier (SHA-256 hash) derived from its content. Importing the same data twice — intentionally or accidentally — produces zero duplicates. The system detects and skips already-ingested records automatically.

**Client benefit:** Safe to re-run imports at any time. No manual deduplication. No risk of inflated counts or double-counted transactions.

### No Silent Data Corruption

All parsing uses fail-closed logic. If a value cannot be cleanly converted — a malformed date, an unexpected text in a price field, a missing required column — the system stops and reports the exact error with context. It never guesses, never substitutes defaults, never silently drops data.

**Client benefit:** If the pipeline completes, the data is correct. If something is wrong, you know immediately and know exactly where.

### Accurate Cross-Timezone Reporting

Timestamps are parsed with full timezone awareness, including daylight saving transitions. Data is stored as UTC internally and converted to display timezones for reporting. No manual timezone math. No off-by-one-hour errors around DST boundaries.

**Client benefit:** Reports are accurate regardless of when or where data was generated. Market-hours analysis is correct across timezone boundaries.

### Safe, Repeatable Automation

The Excel automation system is fully idempotent. Re-running the pipeline against the same data produces byte-identical results. Dashboard formulas are snapshot-verified before and after every import — if a formula changes unexpectedly, the save is aborted.

**Client benefit:** Automation that is safe to schedule, safe to re-run, and safe to trust. No need to manually verify spreadsheet integrity after each update.

### Full Auditability

Every operation is logged to an append-only audit trail. Input data is persisted with cryptographic identifiers. Output can be replayed from saved inputs to verify determinism. Sensitive fields are automatically redacted in logs.

**Client benefit:** Complete operational traceability. Any result can be reproduced and verified from the original inputs.

### Financial-Grade Precision

All monetary values use exact decimal representation — not floating-point approximation. Precision is preserved from raw data through transformation to final output. No rounding errors accumulate across operations.

**Client benefit:** Financial calculations are exact. No unexplained penny discrepancies across reconciliation.

### Automated Daily Data Pipeline

The daily journal update runs as a single command: raw broker export in, clean canonical data out, sensitive file deleted. No manual steps, no opportunity for operator error.

**Client benefit:** Daily workflow takes seconds, not minutes. No risk of running partial pipelines or forgetting cleanup steps. Sensitive raw data is automatically removed after a successful import.

---

## Proof Points (Delivered Work)

### Phase A1 — Raw Data Ingestion
- Deterministic CSV ingestion with strict schema validation
- SHA-256 content-based deduplication
- Idempotent Excel automation with formula preservation
- Canonical domain model (broker-agnostic)
- CI pipeline with automated test enforcement

### Phase A2 — Canonical Data Mapping
- Timezone-aware timestamp normalization (DST-correct)
- Fail-closed type parsing with explicit error context
- Row-atomic canonical population (all-or-nothing writes)
- Decimal precision for all financial values
- 55+ automated test cases including determinism verification
- Verified against 2,470+ real production records

### Phase WF2 — PR Preparation Automation
- Automated governance pipeline: diff scope validation, restricted-path enforcement, test verification
- Rule-based acceptance criteria checking — objective criteria verified automatically; subjective criteria preserved for human review
- Structured artifact output: PR title, validation report, proposed status patch
- Governance rules machine-enforced before any human review begins
- `/pr` command updated (A10): post-create Copilot review reminder added — Copilot review is now a standard step before merge

### Phase WF4 — Daily Ops Automation
- Single-command pipeline: extract → backup → import → derive → delete raw export
- Eliminated silent data-loss failure mode (missing `--account` left canonical columns empty with no error)
- Fixed production fill_id hash instability: positional fallback caused full re-import of 3,600+ fills on every new export; replaced with sort-stable content hash
- Idempotency verified in production: re-run same CSV → 0 added, 3,740 skipped
- Sensitive raw export deleted automatically after successful import

### Phase A3.2 — Fill-ID Stability Fix
- Diagnosed production fill_id hash instability that silently doubled all P/L figures on every Monday YTD re-export
- Root cause: positional sort index tiebreaker meant any new historical fill inserted mid-sort rotated all subsequent fill_ids and triggered full re-import
- Fix: occurrence-counter tiebreaker — stable by content, not position; re-importing same data: 0 added, 4,248 skipped
- Data recovery: journal cleared and rebuilt from full YTD CSV in a single pipeline run; all P/L figures restored and verified against known-good backup

### Phase A3.1 — Import Pipeline Architectural Cleanup
- Eliminated silent data-loss failure mode: omitting `--account` no longer produces structurally incomplete fills invisible to the derive pipeline
- Canonical columns A–K always populated; `account` is a data field written to column I, not a behavior gate
- Test coverage updated to assert correct invariant; broken assertion pattern removed
- `/implement_plan` governance command updated with commit scope enforcement: settings.json restoration, planned-files-only staging, scope gate before commit

### Phase A4 — Dashboard Activation
- Live P/L dashboard auto-populated on every pipeline run: Total Trades, Net P/L, Win Rate, Latest Day P/L, Avg Daily Gain, Avg Daily Loss (excl. top 5 worst days), Monthly P/L, Yearly P/L, All-Time P/L
- Biggest loss days and biggest gain days (top 5 each) with dates — identify outlier sessions at a glance
- Monthly P/L recalculated two ways: excluding top 5 loss days entirely, and with those days capped at -$250 — quantifies the value of a daily hard stop
- Avg Daily Gain (+$133/day) vs Avg Daily Loss excl. outliers (-$76/day) — surfaces typical session performance free from catastrophic outlier distortion
- First 5 Min vs Rest of Day analysis — count, total P/L, win rate, avg P/L/trade for the market open vs rest of session; evidence-based decision support for trading schedule
- Python-written values eliminate Excel formula maintenance and sheet-structure fragility
- Verified live against 1,719 real trades: removing 5 worst days flips all 3 months positive; 5 outlier sessions (148–231 trades each vs median 15) account for the full all-time loss
- Governance improvement: first real end-to-end test of full workflow revealed five missing enforcement steps across `/phase_close` and `/promote`; all fixed in-phase — both commands now enforce pre-conditions, commit side effects, and clean up branch state

### Phase A4.1 — Governance & Dashboard Cleanup
- Branch policy corrected in 6 locations: feature branches now baseline from `develop` (stable staging), not `integration` (may contain unstable in-flight work from other agents)
- `/promote_done` command added: automates post-merge finalization (`git checkout develop && git pull`, `pytest -q`) — one command replaces a two-step manual reminder
- Dashboard Latest Day Trades count added: visible immediately below Latest Day P/L, no manual workbook lookup needed to interpret the P/L number
- 10 deferred acceptance criteria formally verified and checked off across A3.1, A3.2, A4 — all COMPLETE phases now show fully confirmed governance records

### Phase WF5 — Settings Hook
- `PreToolUse` hook added: before any `git add` or `git commit`, auto-runs `git restore .claude/settings.json` — session-accumulated allow entries never reach the committed file
- 15 stale exact-match allow entries replaced with 5 pattern-based entries (`git *`, `pytest*`, `python scripts/*`, etc.)
- Autonomous agent runs (WF6+) fully unblocked: all commands needed for the phase lifecycle are pre-approved via wildcard patterns; no human approval prompts during headless runs

### Phase WF6 — Agent SDK Orchestrator
- `scripts/run_phase.py` drives the full phase lifecycle unattended: branch creation, implementation, pytest gate, PR generation — one command, no human present
- `/phase_start` spec capture: spec pasted into the conversation is written to `NOTES.md` automatically; `run_phase.py` reads it as the implementation prompt
- WF7 was the first phase driven entirely via this orchestrator

### Phase WF7 — Daily Analysis Command
- `/daily_analysis --date YYYY-MM-DD` generates a complete daily trading summary from `journal.xlsx` with no manual steps
- Quantitative metrics: net P&L, session length, cumulative P&L curve, day high/low with times, max drawdown (peak-to-trough with root-cause trade identified), max run-up, long/short breakdown, oversized position inventory, opening range analysis
- AI qualitative layer: Claude reasons over the chronological trade sequence to assess directional bias, detect chasing patterns, evaluate sizing and revenge-trading discipline, and produce a two-sentence verdict
- Dual artifact output: `YYYY-MM-DD.json` (machine-readable, stable schema) + `YYYY-MM-DD.md` (human-readable summary) saved to `artifacts/trading_analysis/`
- Enables future `/weekly_review` and `/performance_trends` commands that read these structured JSON files

### Phase WF8 — Daily Intelligence Enhancement
- `/daily_analysis` extended with per-side avg_win/avg_loss metrics and `discipline_improved` (Yes/No/N/A) + `tomorrow_action_items` (1–3 concrete carry-forward instructions) for session-to-session continuity
- `/weekly_analysis` — aggregates daily JSONs into week-level view: day-of-week breakdown, long/short direction profitability, opening range rollup, discipline metrics, per-trade expectancy computed from journal; `--all-time` flag aggregates all historical sessions; Friday runs include a Claude-generated Week Wrap
- `/morning_report` — Telegram-ready pre-market brief with prior-session flags, carry-forward action items, single-sentence Today's Focus; saved to `artifacts/morning_reports/YYYY-MM-DD.txt`
- Data pipeline forensics: diagnosed timezone-induced fill_id hash collision that would have silently re-imported 5,251 existing fills and doubled all P/L figures when broker export timezone changed PT→ET; identified root cause before any data corruption occurred
- Governance design: established human-AI collaboration boundary for autonomous phase execution — Claude runs all pre-PR steps including `gh pr create`; protected-branch GitHub merges are the human authorization gate
- `scripts/backfill_analysis.py` — populated 46 historical trading dates with quantitative JSON artifacts in a single run; idempotent by default
- `scripts/run_phase.py` extended with `--spec-file <path>` for headless spec injection from disk

### Phase A4.2 — fill_id Normalization
- Diagnosed and eliminated silent journal duplication caused by SHA-256 hash sensitivity to raw string representation: TOS timezone export change (PT→ET) invalidated all 5,251 fill_ids → 0 deduplication matches on next import → full journal re-import and doubled P/L
- Net Price decimal precision drift identified as a second independent failure source (e.g., "445.76667" vs "445.7667" → different hash → missed dedup match)
- Fix: `compute_fill_id` now normalizes Exec Time to UTC (timezone-invariant) and rounds Price/Net Price to 4dp (precision-invariant) before hashing; both normalizations fail-safe with raw-string fallback
- `--source-tz` threaded through the full pipeline (`import_fills` → `run_daily_update.py` → `update_journal_from_export.py`); single CLI flag, default `"America/Los_Angeles"`, no hidden defaults
- `scripts/migrate_fill_ids.py`: one-time migration recomputed all 5,251 existing fill_ids with original PT timezone; NaN representation mismatch (openpyxl `None` vs pandas `float('nan')`) caught during validation and fixed; "Migrated 5251 fill_ids" confirmed
- 3 new test cases: same-moment-different-tz → same fill_id; same-price-different-precision → same fill_id; malformed Exec Time → no exception; 218 tests total

### Phase A4.3 — Day-Bounded FIFO & Content-Based Deduplication
- Diagnosed a two-layer pipeline failure: 163 fills from a YTD re-export had slightly different `Net Price` precision (e.g., `448.66667` vs `448.665`); A4.2's 4dp rounding still produced different hashes → phantom fills imported → day-end TSLA imbalances across 24 dates → FIFO engine cascaded them forward → 0 March trades, dashboard frozen at 2026-02-27
- Primary fix: content-based secondary deduplication in `import_fills()` — after the fill_id check, a second pass uses a content key excluding `Net Price`; re-exports of the same fill with different decimal precision are recognized and skipped without fill_id migration
- Safety net: `derive_trades()` resets open positions at each calendar day boundary; any future deduplication failure is contained at the day boundary rather than cascading
- `validate_daily_flat` redesigned from fail-closed to diagnostic warn-only
- 5 new test cases: `TestContentDedup` (precision drift skipped; two identical fills handled correctly) + `TestDayBoundedFIFO` (3 boundary cases); 223 tests total
- Journal accuracy verified: 2,229 pre-3/25 trades and P/L match known-good reference exactly after cleanup

### Phase WF9 — Monthly Analysis Command
- `/monthly_analysis` completes the daily→weekly→monthly intelligence hierarchy: one command aggregates all JSON artifacts for a target month into a structured summary
- Outlier-capped P&L: loss days floored at -$250; raw vs capped vs delta always shown — when one or more catastrophic days are distorting the headline, the Month Wrap calls it out explicitly (delta > $200 threshold)
- Week-by-week ISO breakdown with correct cross-month boundary grouping
- Opening Range Analysis: OR window (6:30–7:00 PST) isolated — gross loss, gross win, net P&L, and drawdown-concentrated day count for the month. Verified March 2026: OR Net P&L -$622.06 on 17/18 concentrated days
- Backwards-compatible schema evolution: `/daily_analysis` updated to persist OR P&L fields in artifacts; journal-query fallback covers all historical months without re-runs
- Prior month comparison: parses the prior artifact for P&L delta, avg daily delta, and chasing rate delta; graceful fallback when no prior artifact exists
- Artifacts saved to `artifacts/monthly_analysis/YYYY-MM.md` — consumed by the next month's prior-month comparison

### Phase WF10 — Daily Reminder Command
- `/daily_reminder` synthesizes recurring behavioral violations across the last N sessions into standing rules with CRITICAL/WARNING/OK violation-rate evidence — pre-session coaching grounded in data
- Three standing rules (direction limit, size gate, opening range) hardcoded verbatim; violation rates computed from Python loader; each CRITICAL alert cites the most recent concrete example from session data
- Dual session accounting: quantitative-only sessions count in rate denominators; only sessions with qualitative data contribute action items and verdicts — accurate rates even when qualitative sessions are sparse
- Output is Telegram-paste ready: plain text, ≤60 chars/line, ALL CAPS headers, no markdown
- Complements `/morning_report` (single-session) and `/weekly_analysis` (weekly view) with cross-session behavioral pattern evidence

### Phase WF11 — WF Cleanup Bundle
- `/daily_update` command rewritten to call `run_daily_update.py` — Schwab API path auto-selected when `SCHWAB_CLIENT_ID` is set; CSV fallback when not; actionable error with remediation steps when neither is available
- `run_phase.py` per-step timing added: autonomous phase execution now logs `[started HH:MM:SS]` and `[elapsed Xm Ys]` per stage — execution time visible in every log without external tooling
- Backlog updated: weekly/monthly JSON sidecar items documented; WF12 launchd phase renamed accordingly

### Phase A5 — Schwab API / TOS Pull
- Replaced manual TOS CSV export with Schwab Developer API — last daily manual step eliminated
- OAuth 2.0 token lifecycle: `oauth_client.py` handles refresh, caching, and `from_env()` credential loading; one-time setup via `schwab_auth.py` browser flow; subsequent runs fully automated
- `fill_id = schwab_<activityId>`: broker-assigned ID prefix prevents collision with existing SHA-256 CSV fill_ids — both ID schemes coexist in same journal without migration
- `import_fills_from_objects()` added to `import_to_excel.py`: accepts pre-built `Fill` objects directly, shares all dedup logic with CSV path, zero changes to existing import code
- `schwab_fetch_bars.py` saves 1-min OHLCV bars to `artifacts/market_data/YYYY-MM-DD/<SYMBOL>_1min.json` for deterministic A6 setup classification replay
- CSV fallback preserved: `run_daily_update.py` auto-selects Schwab path when `SCHWAB_CLIENT_ID` is in env; falls back to CSV with warning if absent
- 28 new tests with fully mocked HTTP; 251 total passing

### Phase A5.1 — Dashboard Gross P/L, Commissions, and Fees
- Dashboard now shows four rows per latest day: Gross P/L, Commissions, Fees, Net P/L — explains the full broker statement without manual calculation
- Root cause of discrepancy: Schwab API fills include regulatory fees (SEC + FINRA TAF) absent from TOS CSV exports; $45.77 in fees on a high-volume TSLA day was the first visible instance
- Backward-compatible addition: no existing rows changed; net P/L row preserved; no tests modified

### Phase A5.2 — Options Tracking
- Options activity now visible on the dashboard for the first time: Contracts Traded (all-time), Net Premium (all-time), Latest Day Net Premium
- Cash flow basis with 100x per-contract multiplier: SELL = premium collected, BUY = premium paid; commissions and fees deducted; labeled clearly as "cash flow basis" (not FIFO P/L)
- `raw_spread` field added to `Fill` dataclass; options fills identified without requiring a full option symbol
- `write_dashboard()` backward-compatible: existing dashboards unaffected when `options_fills` is not provided
- 251 tests passing; no existing tests modified

### Phase A5.3 — Schwab OAuth Refresh Token Persistence
- Fixed the silent OAuth token expiry bug that killed the daily launchd pipeline after 7 days
- `_refresh_access_token()` persists the new refresh token to `.env` via `dotenv.set_key()` after every successful refresh — token chain is now self-renewing with no manual re-authorization needed
- `env_path` threaded through constructor and `from_env()` with fail-safe guards; 5 new unit tests; zero regressions

### Phase WF12 — launchd + Telegram + MEMORY.md Injection
- Daily pipeline now runs fully unattended at 17:30 PST via macOS launchd — no human at the keyboard required
- Morning report delivered to Telegram at 06:15 PST via `send_morning_report.py`; template + install script pattern keeps all machine-specific paths out of git
- `run_phase.py` now loads MEMORY.md into every Agent SDK session — autonomous runs have access to the same accumulated behavioral rules as interactive sessions; path resolved dynamically with no hardcoded user paths

### Phase WF13 — Full Daily Pipeline Automation
- `run_daily_pipeline.py` delivers complete post-market intelligence daily at 13:15 PST: fills imported, LLM analysis generated, Telegram reports sent — zero human interaction
- Agent SDK drives `/daily_analysis` and `/weekly_analysis` headlessly, producing the same LLM-written chasing detection, discipline notes, and action items as a manual session
- Pipeline fails hard only if data import fails (stale data → no analysis); Telegram delivery is gracefully degraded if credentials absent

### Phase WF15 — Morning Report Weekend Skip Fix
- Fixed the Monday morning Telegram gap: Friday pipeline was generating Saturday filenames (`today + 1`), which the 06:15 weekday send job never finds on Monday
- One-line weekday check in `run_daily_pipeline.py` — Friday adds 3 days (Monday), all other weekdays add 1 day; zero regressions

### Phase WF14 — Monthly P&L Table
- "All-Time Monthly P&L" section added to `/monthly_analysis`: every month in the journal shown chronologically with net P&L; current month marked with `←` for immediate orientation
- Reads from `trades_derived` using the same grouping as the dashboard — values always match the source of truth, no divergence risk
- Fail-open: any read error silently omits the section; rest of analysis output unaffected; included in saved `.md` artifact automatically

### Phase A6 — Tagging, Rule Compliance & Decision Quality
- 14 auto-computed classification tags added to every trade in `trades_derived` (columns 15–28): auction state, setup type (ORB/ORB_trap/VWAP_reclaim/momentum/countertrend), location (range_high/range_low/vwap/breakout/extension/mid_range), market structure (trend/balance/compression/expansion), acceptance type, setup quality score (0–6), VWAP condition, entry type, decision quality, rule compliance, MAE, MFE
- 2 manual-only fields (`execution_quality`, `mistake_tag`) preserved via snapshot-before-clear — pipeline never overwrites post-session annotations
- Fail-open: missing bar files → empty tags; pipeline never crashes on incomplete market data
- 53 new unit tests; 309 total passing

### Phase WF16 — Session Forensic Analysis (Complete)
- Enforced backlog hygiene: `/phase_start` now commits a backlog cleanup scan before scaffold runs, ensuring `project_status.md` is always current at branch creation
- Delivered `/session_forensic` command: intraday P&L timeline, hourly breakdown, direction split with verdict, worst-5 trades with FIFO annotation, four rule simulations, A6 tag summary with per-criterion breakdown, and LLM observations adapted for Red/Green/Flat sessions
- Pipeline auto-triggers forensic and appends to Telegram when |net_pnl| ≥ $200; skips silently on flat days
- 23 new unit tests; 332 total passing

### Phase A7 — Analytics & Performance Intelligence (Complete)
- Computed historical edge table from 1,685 tagged trades (Mar 5 2026+): expectancy, win rate, 95% CI half-width, and edge_signal per tag combination at depths 1–3
- Curated 4 WF17-relevant depth-3 triples to prevent combinatorial explosion while retaining actionable signal
- Exported `lookup_edge()` as WF17 public interface — depth-fallback search (3→2→1) for live setup queries
- Full A-track compliance: kill switch, 5 audit events, input snapshot, schema gate; 24 new tests; 357 total passing

### Phase WF22-HF1 — Test Suite Hardening: OAuth Mock Gap Fix (Complete)
- Patched `os.getenv` in 7 `test_run_daily_update.py` tests; prevents real Schwab API calls in CI; 434/434 pass

### Phase WF22 — Alert Journal: Persistent Alert Storage and Replay (Complete)
- Added `Alert` ORM model (18 columns) to `core_os/db/models.py`; `alerts` table auto-created in `bars.db` at startup
- `setup_detector.py` now persists every fired alert via fail-open `_persist_alert()` — daemon uptime not blocked by journal writes
- `replay_alerts.py`: queries alerts + bars, matches by nearest bar (±90s), simulates 5-bar exit P&L (100 shares), saves `artifacts/alert_replay/YYYY-MM-DD.md`
- `run_daily_pipeline.py`: step 2c runs replay; sends report to Telegram if alerts exist (separate message, independent 4000-char limit)
- 22 new tests; System Architecture section added to `context/project_status.md`; WF-track; full suite passes

### Phase WF27 — Intraday P&L: MCP Tool + Telegram /status (Complete)
- `get_intraday_pnl` MCP tool: live FIFO P&L from `intraday_fills` — realized P&L, open position, win/loss breakdown
- `scripts/telegram_bot.py`: long-polling bot; `/status` replies with intraday scorecard from phone
- Shared `_compute_intraday_pnl()` used by both channels — no duplication; kill-switch-aware; CHAT_ID-filtered
- launchd plist template for 24/7 daemon operation; 17 new tests; 512 total pass

### Phase WF26 — Log Timestamps: Remaining 21 Scripts (Complete)
- `_log()` pattern extended to all 21 remaining scripts; entire `scripts/` directory now time-stamped
- Machine-parsed stdout (backlog_reader, JSON outputs) preserved as bare `print()`
- 456 tests pass; no regressions

### Phase WF25 — Log Timestamps: All Launchd-Managed Scripts (Complete)
- `_log(msg, error=False)` pattern extended to `run_daily_pipeline.py`, `journal_backup.py`, `send_morning_report.py`, `run_autonomous_scheduler.py`
- Consistent `[script_name] HH:MM:SS message` format across all 5 launchd daemon log files
- 456 tests pass; no regressions

### Phase WF24 — Setup Detector Logging Timestamps (Complete)
- `scripts/setup_detector.py`: `_log(msg, error=False)` helper added; 15 `print()` calls replaced; `HH:MM:SS` prefix on every line; errors to stderr
- `tests/scripts/test_setup_detector.py`: `TestLogTimestamp` class — timestamp format, stderr routing, stdout default
- 456 total tests pass

### Phase WF23 — Autonomous Scheduler: Backlog-Driven Headless Phase Execution (Complete)
- `scripts/backlog_reader.py`: regex-based parser reads `project_status.md`, returns next pending phase `(phase_id, slug)` — 14 unit tests
- `scripts/run_autonomous_scheduler.py`: kill-switch-first orchestrator; reads backlog, launches `run_phase.py --auto-pr`
- `scripts/run_phase.py`: `--auto-pr` flag added; `_auto_gh_pr_create()` reads `pr_draft.md` + `pr_title.txt`, fires `gh pr create` automatically
- `config/launchd/com.raheem.agentos.autonomous_scheduler.plist.template`: weekday 08:00 schedule, kill-switch aware
- 19 new tests; 453 total pass; human role reduced to GitHub PR merge only

### Phase WF21 — Claude Session Pre-flight Check for Pipeline (Complete)
- Added pre-flight `claude --version` check in `run_daily_pipeline.py` using `shutil.which` with expanded PATH (handles launchd's minimal environment)
- Session expiry now triggers immediate Telegram alert and clean exit 1 before any Agent SDK calls — eliminates cryptic mid-pipeline failures
- Fail-open on Telegram: missing credentials → skip alert, still exit 1
- WF-track; 412 tests pass

### Phase WF20 — Journal Backup via rsync (Complete)
- launchd plist template on MacBook rsyncs `data/` from Mac Mini to MacBook at 1:30 PM PST Mon–Fri (15 min after daily pipeline)
- `rsync -av --delete` propagates all additions and deletions; four-placeholder template convention for easy per-machine installation
- Zero Python changes (WF-track); full suite 405 passed

### Phase WF19 — Schwab OAuth Token Keepalive & Failure Alerting (Complete)
- Eliminated silent OAuth expiry: `schwab_token_keepalive.py` runs as step 0 of daily pipeline; forces token rotation each trading day, continuously resetting the 7-day expiry window
- All three Schwab OAuth callers (`schwab_token_keepalive`, `schwab_fetch_fills`, `setup_detector`) send immediate Telegram alerts on `OAuthError` with re-auth instructions
- `_oauth_alert_sent` module flag in `setup_detector` ensures exactly one Telegram fires per daemon lifetime — no alert storms on repeated poll failures
- Pipeline integration is fail-open: keepalive failure does not abort analysis or report delivery steps
- 8 new tests; 405 total passing

### Phase WF18 — Failed Breakout Detection (Complete)
- Detects breakout traps in real-time: when a `range_breakout` alert fires and price reverses through the breakout level, fires `failed_breakout` alert in opposite direction
- Scans `recent_alerts` for recent range breakouts within cooldown window (10 bars); no re-inspection of historical bars required
- Dedup key `("failed_breakout", direction, bucket)` distinct from `("range_breakout", ...)` — both alerts coexist without collision
- A7 edge lookup applies immediately: `acceptance_type = "failed_breakout"` already present in edge table from historical trade tagging
- 6 new tests; 396 total passing

### Phase WF17 — Real-Time Setup Alerting (Complete)
- Replaced TOS screenshot → ChatGPT → checklist workflow with autonomous polling daemon (`setup_detector.py`)
- Polls Schwab API every 60s during market hours (6:25–13:05 PST weekdays); detects 4 patterns (VWAP acceptance/rejection, range breakout, VWAP reclaim); sends Telegram TRADE / NO-TRADE / UNCERTAIN recommendation
- A7 edge data (`lookup_edge()`) drives each recommendation — data-driven, not intuition-driven
- Kill switch support; `--dry-run` mode; fail-open Telegram (detection never crashes on send errors)
- Wired bar fetch + re-derive as fail-open steps 1.5/1.6 in `run_daily_pipeline.py` — permanently fixes silently-empty tag columns on every daily pipeline run
- 34 new unit tests; 391 total passing

### Hotfix WF17-HF2 — Setup Detector Caffeinate Fix (Complete)
- Diagnosed 26–70 minute polling gaps on second live trading day: macOS idle sleep pauses `time.sleep()`, freezing the daemon mid-poll
- Fixed by wrapping daemon with `/usr/bin/caffeinate -i` in launchd plist — prevents idle sleep during market hours, no daemon code changes required

---

### Hotfix WF17-HF1 — Setup Detector Launchd & Timezone Fixes (Complete)
- Fixed stdout buffering: added `PYTHONUNBUFFERED=1` to launchd plist so logs flush immediately
- Fixed timestamp display: replaced hardcoded `UTC-8` with `datetime.now()` for automatic PST/PDT handling
- Fixed launchd fire time: corrected from 14:25 UTC (7:25 AM PDT) to 13:25 UTC (6:25 AM PDT)

---

### Phase A8 — SQLite Bar Migration (Complete)
- Migrated JSON bar files into SQLite via SQLAlchemy ORM + Alembic; connection string swap to PostgreSQL requires zero code changes
- `tag_engine._load_bars()` reads SQLite first, falls back to JSON — pipeline unaffected during incremental rollout
- Idempotent migration script (UniqueConstraint + INSERT OR IGNORE); safe to re-run after partial failures
- Full A-track compliance: kill switch, audit events, input snapshot, schema-validated summary artifact
- 7 new tests; 412 total passing

### Phase A9 — Intraday Fills Daemon (Complete)
- `fills_daemon.py` polls Schwab transactions every 60s during market hours; persists fills to `intraday_fills` table in `bars.db` — no `journal.xlsx` touch during trading (eliminates file-lock risk)
- JSON schema gate (`schemas/schwab_transactions.json` — first schema in repo) fails-open at poll-cycle level: bad response skips cycle, daemon keeps running
- Full A-track compliance: kill switch at entry + per-cycle, input snapshot before mapping, audit events per cycle
- Idempotent upsert on `external_trade_id`; Alembic migration adds table to existing `bars.db`
- `--dry-run` + `--once` flags; launchd plist template (6:25 AM Mon–Fri, caffeinate)
- 14 new tests; 470 total passing

### Phase A10 — MCP Server for Journal Workbook (Complete)
- `journal_mcp_server.py` runs on Mac Mini via stdio — Claude Code connects, no ports or Docker needed
- 6 tools: `get_intraday_fills`, `get_trades`, `get_today_summary`, `get_edge`, `get_bars`, `get_performance_summary`
- Kill switch check at every tool call; all timestamps converted to Pacific before returning to Claude
- Audit event per tool call via `AuditLogger` — consistent with pipeline audit trail
- `config/mcp_settings_template.json` for plug-and-play Claude Code wiring
- 16 tests; 486 total passing

### Phase A11 — Journal SQLite Migration (Complete)
- `FillRecord` and `TradeRecord` ORM models added to `core_os/db/models.py`; Alembic migration c3f1a2b4d5e6 creates both tables with UNIQUE constraints
- Dual-write in pipeline: `import_to_excel.py` calls `write_fills_to_db()`; `run_daily_update.py` calls `export_trades_to_db()` after xlsx write
- SQLite-first readers in `compute_edge_table.py`, `session_forensic.py`, `backfill_analysis.py` — xlsx fallback with `UserWarning`
- Manual field preservation: snapshot → DELETE → INSERT → restore pattern ensures `execution_quality` and `mistake_tag` survive re-derivation
- MCP server extended: 9 tools total (`get_fills`, `get_trades` → SQLite, `get_summary` new)
- One-time migration script: `scripts/migrate_journal_to_sqlite.py` with `--dry-run` flag; idempotent via IntegrityError catch
- 60 new tests; 546 total passing

### Hotfix A8-HF1 — schwab_fetch_bars Direct Bar Table Write (Complete)
- `schwab_fetch_bars.py` saved bars to JSON only; `backfill_bars.py` skipped dates with no trades; `compute_levels.py` silently failed with "no bars for today"
- Fixed with `_write_bars_to_db()` helper — bars written to SQLite on every fetch (new or cached); duplicates skipped via IntegrityError; fail-open

### Hotfix WF34-HF3 — journal_backup launchd Fix (Complete)
- Three-cause diagnosis for persistent launchd failure: (1) inline XML comment inside plist `<dict>` rejected by launchd runtime parser; (2) `com.apple.macl` TCC attribute on old log files blocked stdout/stderr; (3) fast exit triggered EX_CONFIG throttle
- Fixed: remove dict comment from template, delete TCC-locked log files, add `time.sleep(15)` to satisfy launchd minimum runtime

### Hotfix WF32-HF1 — Trade Plan API Key Isolation (Complete)
- Diagnosed unexpected API billing ($10.15 over 3 days): `ANTHROPIC_API_KEY` in `.env` was picked up by `run_phase.py` Agent SDK, overriding Claude Code subscription auth with per-token billing
- Fixed by renaming to `TRADE_PLAN_API_KEY` in `generate_trade_plan.py` — `run_phase.py` falls back to subscription auth; `generate_trade_plan.py` continues to work with renamed key

### Hotfix WF34-HF2 — journal_backup ThrottleInterval (Complete)
- `journal_backup` launchd job silently stopped after 3 runs; diagnosed via `launchctl print` showing EX_CONFIG and `runs = 3`; root cause was launchd throttling short-lived jobs
- Fixed with `ThrottleInterval=0` in plist template; installed plist reloaded; exit code reset to 0

### Hotfix WF34-HF1 — fills_daemon KeepAlive (Complete)
- `fills_daemon` plist had no `KeepAlive` — a mid-session crash left it dead until next morning, silently missing all fills for the rest of the day; detected by `journal_integrity_check` (fill count mismatch)
- Fixed with `KeepAlive` + `SuccessfulExit=false`: restart on crash, not on clean exit (exit 0); no code changes to the daemon itself

### Phase WF34 — Plan-Zone Alert Monitor (Complete)
- `plan_monitor.py` daemon: loads today's trade plan from `trade_plans` DB (eod > premarket preference), polls Schwab API every 60 seconds for current TSLA price, checks if price is within ±0.3% buffer of any WF32 setup zone
- Ranked Telegram alerts: 🎯 PRIMARY / 🔶 SECONDARY / 🔹 TERTIARY — each includes direction, zone range, entry type, stop, T1, T2; one alert per setup per session (dedup by rank:zone_low key)
- Kill switch checked at startup and each poll cycle; clean exit at 1:00 PM PST; DST-safe via `datetime.now(ZoneInfo("America/New_York"))`
- `com.raheem.agentos.plan_monitor.plist`: local-time schedule (6:30 AM weekdays), caffeinate to prevent idle sleep during market hours
- Bonus fix: `journal_backup.py` daily SSH auth failures permanently resolved by adding `-o IdentitiesOnly=yes` to rsync SSH options
- 26 unit tests (is_in_zone, build_alert_key, should_alert, load_today_plan, parse_setups, format_zone_alert); 751 total passing; WF-track

### Phase WF33 — Backtesting Framework (Complete)
- `backtest_levels.py`: reads levels + bars tables; `pick_direction` uses room_up vs room_down to adjacent levels to determine LONG/SHORT; `find_zone_touch` detects first bar entering zone (expanded by proximity_pct); `simulate_trade` exits at +target or -stop pts; one trade per day; configurable via `--shares`, `--target`, `--stop`, `--proximity-pct`, `--min-room`
- `backtest_trade_plan.py`: reads trade_plans + bars; simulates against Claude-generated setup zones (PRIMARY → SECONDARY → TERTIARY); filters setups where |target_1 - entry| < min_room; direction comes from the plan's own field
- Core helpers (`pick_direction`, `find_zone_touch`, `simulate_trade`, `compute_stats`) are pure functions — no DB calls; 30 unit tests run without any test fixtures or mocking
- Summary output: total P&L, win/loss/no-trade counts, win rate, expectancy, max drawdown, max consecutive losses, max day loss
- Reports saved to `artifacts/backtest/` with timestamped filename (reruns never overwrite prior results)
- 712 tests passing (30 new)

### Phase WF32 — AI Trade Plan Generation (Complete)
- `generate_trade_plan.py`: reads WF31 levels + market_state_signals from bars.db, calls Claude Haiku API, validates JSON response against strict schema (entry_type enum enforces Fade/Pullback; system prompt embeds explicit field names to prevent Claude output field drift)
- Fail-closed at every failure point: no levels → exit cleanly; API exception → return; JSON parse failure → return; schema validation failure → return
- `raw_claude_response` stored in trade_plans table for full audit trail; prompt caching reduces API cost (~$0.09/month)
- EOD mode (1:10 PM PT, 5 min after WF31): full trade plan; premarket mode (6:20 AM PT): updated plan with `key_shift` incorporating overnight action
- `TradePlan` ORM model; Alembic migration `d4e5f6a7b8c9`; launchd plists with pre-filled `/Users/rmac` paths
- `schwab_fetch_bars`: automated via new launchd job (6:10 AM + 1:00 PM PT); symbol lookup fixed to query `intraday_fills` (real-time) before falling back to `trades`/xlsx
- `journal_backup`: corrected from Mini to MacBook; bars.db excluded (not needed on MacBook); Telegram only fires when files actually transferred
- `run_daily_pipeline.py`: step 2d added — `compute_edge_table.py` runs after `replay_alerts` daily, keeping `pattern_edge.json` current for setup_detector
- 682 tests passing

### Phase WF31 — Level Detection Engine (Complete)
- `compute_levels.py`: reads 1-min bars from bars.db, detects 8 level types (PDH/PDL/PDC/today_high/today_low/swing/multi-touch/VWAP/round), clusters into zones (±0.15% band) with boundary-overlap deduplication, scores by significance (touch count × recency weight + type bonus), flags chop zones (`is_tradeable=False`) for adjacent high-touch levels within 2× ATR; PDH/PDL/PDC structurally exempt from chop
- DST-aware session filtering: bars stored as fixed UTC-8; `zoneinfo` converts to ET before applying market-hour filters — prevents silent exclusion of the first hour of every summer session
- PDH/PDL/PDC guaranteed in output regardless of score rank; when close falls in same zone as PDH/PDL, label merged (e.g. "PDL/PDC") to communicate close-at-extreme context to WF32
- `Level` + `MarketStateSignal` ORM models; Alembic migration `b2c3d4e5f6a7`
- EOD mode (1:05 PM PT): writes top 5 zones + market state signals; basic Telegram summary
- Premarket mode (6:15 AM PT): updates `premarket_status` (VALID/BROKEN/WATCH) on existing levels
- Gate 2 in `setup_detector`: price must be within `is_tradeable=True` zone with `significance_score >= 2`; only TRADE → Telegram; UNCERTAIN stored silently; NO-TRADE dropped
- Gate 1 refinement: INSUFFICIENT_DATA falls through to tag edge; NEGATIVE_EDGE hard blocks
- 2 launchd plists (EOD + premarket); 641 tests passing

### Phase WF30 — Alert Outcome Feedback Loop (Complete)
- Closed the feedback loop between `replay_alerts.py` computed outcomes and the A7 edge engine — previously, WIN/LOSS/FLAT outcomes were computed but discarded to markdown, keeping all 90 historical alerts stuck at `UNCERTAIN`
- Added 4 nullable replay outcome columns to `Alert` model + Alembic migration; `replay_alerts.py` now persists outcomes to DB after computing (idempotent); `--backfill` flag loops all dates ≥ `--since` for historical population
- New `compute_pattern_edge()` groups replayed alerts by `pattern_type + direction`, applies MIN_PATTERN_SAMPLE=15 guard, saves `pattern_edge.json`; called from `compute_edge_table.py` main()
- `setup_detector` loads `pattern_edge.json` at startup (fail-open if missing); `make_recommendation()` checks pattern edge first, falls back to tag-based edge, then UNCERTAIN — enables TRADE signals based on actual alert performance
- 21 new tests; 573 total passing; WF-track

### Phase WF29 — Journal Integrity Check (Complete)
- Daily automated verification that bars.db (SQLite) and journal.xlsx stay in sync during the A11 dual-write transition — prevents silent divergence going undetected for days
- Five checks per run: fill count SQLite vs xlsx, trade count SQLite vs xlsx, pipeline error scan (internal pipeline log for `WARNING: export_trades_to_db failed`), manual field preservation (execution_quality/mistake_tag rows match), P&L delta between `get_summary` computation and xlsx dashboard (flagged when |delta| > $0.01)
- Telegram report delivered at 1:45 PM PST Mon–Fri via launchd on Mac Mini — 15 minutes after journal_backup rsyncs the final state
- Fail-open on Telegram; `--dry-run` flag for local testing; `_log()` timestamps throughout; WF-track (no domain changes)

---

## Architecture Guarantees

These are not design goals — they are tested and enforced:

| Guarantee | Enforcement |
|---|---|
| No silent corruption | Fail-closed parsing; explicit `MappingError` on any invalid input |
| No duplicate records | SHA-256 content hashing; idempotent append logic |
| No precision loss | `Decimal` type throughout; no float conversion for financial data |
| No timezone errors | `ZoneInfo`-based conversion; DST-aware; UTC storage |
| No formula damage | Before/after snapshot verification on every import |
| Reproducible output | Deterministic replay from persisted input artifacts |

---

## Engagement Model

Work is delivered in governed phases with explicit acceptance criteria. Each phase is independently testable, independently deployable, and does not begin until the previous phase is complete and verified. Before any PR is opened, an automated validation pipeline enforces governance rules — diff scope, test passage, and template compliance — so human review focuses on substance, not process compliance. This eliminates scope creep and ensures every delivered increment is production-ready.
