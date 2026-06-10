# WF22 — Alert Journal

## Context

setup_detector.py fires Telegram alerts in real time but has no memory of what it
alerted. After a trading session there is no way to answer: "how many setups fired
today?", "what was the average edge signal?", or "if I had taken every alert, what
would my hypothetical P&L be?". WF22 fixes this by persisting every fired alert to
the `alerts` table in the existing `data/bars.db` SQLite database. A companion
script (`scripts/replay_alerts.py`) replays any date's alerts against the already-
stored bar data and computes hypothetical trade outcomes. The replay report is saved
as an artifact and delivered to Telegram via `run_daily_pipeline.py`, alongside the
session forensic report.

**Future — actual vs. alert comparison:** Once journal.xlsx data is migrated to
SQLite (A11), a single SQL join will answer "alert fired at 06:39 — did you trade
within 5 minutes?". That analysis is scoped to A11 or a follow-on phase.

**WF-track phase.** No changes to `domain/`, `adapters/`, `core_os/schemas/`, or
`core_os/audit/`. The only `core_os/` touch is adding the `Alert` ORM model to
`core_os/db/models.py`.

---

## Scope

### Files to create

- `scripts/replay_alerts.py` — replay a date's alerts against bar data; save artifact + print P&L table
- `tests/scripts/test_replay_alerts.py` — unit tests for replay logic
- `tests/core_os/db/test_alert_model.py` — ORM model insert/query round-trip
- `context/phases/wf22_alert_journal/NOTES.md` — this file

### Files to modify

- `core_os/db/models.py` — add `Alert` ORM model
- `scripts/setup_detector.py` — persist each fired alert to SQLite (fail-open)
- `scripts/run_daily_pipeline.py` — add step 2c: run replay_alerts, send report to Telegram
- `tests/scripts/test_setup_detector.py` — add `TestAlertPersistence` class
- `context/project_status.md` — WF22 phase section + COMPLETE heading + Architecture section (new, at top)
- All 5 career docs

---

## Schema — `alerts` table

Add `Alert` to `core_os/db/models.py` alongside `Bar`:

```python
from sqlalchemy import Column, DateTime, Float, Integer, String

class Alert(Base):
    __tablename__ = "alerts"

    id               = Column(Integer, primary_key=True, autoincrement=True)
    symbol           = Column(String,   nullable=False)
    fired_at         = Column(DateTime, nullable=False)   # naive PST, from setup.trigger_bar_ts
    pattern_type     = Column(String,   nullable=False)   # vwap_acceptance|vwap_rejection|range_breakout|vwap_reclaim
    direction        = Column(String,   nullable=False)   # LONG|SHORT
    reference_level  = Column(Float,    nullable=False)   # VWAP value or session high/low
    current_price    = Column(Float,    nullable=False)   # bar close at alert time
    location_tag     = Column(String,   nullable=False)
    acceptance_type  = Column(String,   nullable=False)
    setup_tag        = Column(String,   nullable=False)
    market_state     = Column(String,   nullable=False)
    auction_state    = Column(String,   nullable=False)
    edge_signal      = Column(String,   nullable=True)    # POSITIVE_EDGE|NEGATIVE_EDGE|UNCERTAIN|NEUTRAL|INSUFFICIENT_DATA|None
    expectancy       = Column(Float,    nullable=True)    # from edge table; None if no entry
    win_rate         = Column(Float,    nullable=True)    # from edge table; None if no entry
    recommendation   = Column(String,   nullable=False)   # TRADE|NO-TRADE|UNCERTAIN
    dry_run          = Column(Integer,  nullable=False, default=0)  # 1 if --dry-run flag was set

    def __repr__(self) -> str:
        return f"<Alert {self.symbol} {self.fired_at} {self.pattern_type} {self.direction} {self.recommendation}>"
```

No `UniqueConstraint` — the same setup can re-fire after cooldown resets.

---

## Implementation — `core_os/db/models.py`

Add the `Alert` class definition shown above. No other changes to this file.

After adding the model, `create_all` (called at `scripts/backfill_bars.py` startup)
will auto-create the `alerts` table on next run. setup_detector also calls
`Base.metadata.create_all(engine)` at startup — ensure both scripts call this.

---

## Implementation — `scripts/setup_detector.py`

### Imports to add (near top, with other stdlib/third-party imports)

```python
from core_os.db.engine import SessionLocal, engine
from core_os.db.models import Alert, Base
```

### Startup (inside `main()`, after kill switch check, before poll loop)

Add one line after `edge_table = _load_edge_table()`:

```python
Base.metadata.create_all(engine)  # ensures alerts table exists
```

### Persist alert (inside the `for setup in setups:` block, after `recent_alerts[key] = AlertRecord(...)`)

Add a helper function at module level (near `_send_telegram`):

```python
def _persist_alert(setup: DetectedSetup, edge, recommendation: str,
                   symbol: str, dry_run: bool) -> None:
    """Write fired alert to alerts table in bars.db. Fail-open."""
    try:
        edge_signal  = edge["edge_signal"]  if edge else None
        expectancy   = edge["expectancy"]   if edge else None
        win_rate     = edge["win_rate"]     if edge else None
        with SessionLocal() as session:
            alert = Alert(
                symbol          = symbol,
                fired_at        = setup.trigger_bar_ts,
                pattern_type    = setup.pattern_type,
                direction       = setup.direction,
                reference_level = setup.reference_level,
                current_price   = setup.current_price,
                location_tag    = setup.location_tag,
                acceptance_type = setup.acceptance_type,
                setup_tag       = setup.setup_tag,
                market_state    = setup.market_state,
                auction_state   = setup.auction_state,
                edge_signal     = edge_signal,
                expectancy      = expectancy,
                win_rate        = win_rate,
                recommendation  = recommendation,
                dry_run         = 1 if dry_run else 0,
            )
            session.add(alert)
            session.commit()
            print(f"[setup_detector] Alert persisted: id={alert.id}", flush=True)
    except Exception as e:
        print(f"[setup_detector] WARNING: failed to persist alert: {e}", file=sys.stderr)
```

Call it in the poll loop immediately after `recent_alerts[key] = AlertRecord(...)`:

```python
_persist_alert(setup, edge, recommendation, args.symbol, args.dry_run)
```

This call is fail-open — if SQLite write fails (disk full, locked), the daemon keeps running.

---

## Implementation — `scripts/replay_alerts.py`

Standalone script. Reads alerts from SQLite for a given date, looks up bars for that
date, and for each TRADE/UNCERTAIN alert simulates entry at `current_price` and exit
at bar close after `exit_bars` bars (default 5), computing hypothetical P&L.

### Usage

```bash
python scripts/replay_alerts.py [--date YYYY-MM-DD] [--symbol TSLA] [--exit-bars 5]
```

Defaults: today's date, TSLA, 5 bars.

### Logic

```
For each alert on --date for --symbol:
  1. Find the triggering bar index in bars (match by timestamp ± 1 min)
  2. Entry price = alert.current_price
  3. Exit bar = bars[trigger_idx + exit_bars] if it exists, else last bar
  4. Exit price = exit_bar["close"]
  5. direction: LONG → pnl = exit_price - entry_price
                SHORT → pnl = entry_price - exit_price
  6. Per-share P&L; assume 100 shares for dollar P&L
  7. Store: fired_at, pattern_type, direction, recommendation, entry_price,
            exit_price, pnl_per_share, pnl_dollar (100sh), outcome (WIN|LOSS|FLAT)
```

### Output (printed to stdout)

```
=== Alert Replay: TSLA  2026-04-22 ===
Exit bars: 5  (≈5 minutes after alert)

  Time    Pattern              Dir    Rec        Entry    Exit   P&L/sh  $P&L(100sh)  Result
  06:39   vwap_acceptance      LONG   TRADE      365.48  366.10   +0.62    +$62.00     WIN
  07:12   range_breakout       LONG   TRADE      368.00  367.50   -0.50    -$50.00     LOSS
  ...

Summary
  Alerts fired:      N
  TRADE alerts:      N
  Hypothetical P&L:  +$X.XX  (100 shares per alert)
  Win rate:          X/N (X%)
```

Print "No alerts found for TSLA on YYYY-MM-DD." if table is empty for that date.

### Functions to implement

`_load_alerts(date_str: str, symbol: str) -> list[dict]`
- Query `alerts` table with `fired_at >= date 00:00` and `< date+1 00:00` and `symbol == symbol`
- Return list of dicts; [] if no rows

`_load_bars_for_replay(date_str: str, symbol: str) -> list[dict]`
- Query `bars` table for same date/symbol; return sorted by timestamp
- Return [{"ts": datetime, "close": float, ...}]

`_find_trigger_bar_index(bars: list[dict], fired_at: datetime) -> int | None`
- Linear scan; return index where bar["ts"] == fired_at or nearest within 90 seconds
- Returns None if no match (bars missing for that time)

`simulate_replay(alerts: list[dict], bars: list[dict], exit_bars: int) -> list[dict]`
- Core replay logic; returns list of result dicts
- Include alerts with recommendation in ("TRADE", "UNCERTAIN") — exclude NO-TRADE
- For each alert: find trigger bar, compute entry/exit, return result dict

`format_replay_report(results: list[dict], date_str: str, symbol: str, exit_bars: int) -> str`
- Returns formatted table as shown above

`main()`
- argparse: --date, --symbol, --exit-bars
- Call _load_alerts, _load_bars_for_replay, simulate_replay, format_replay_report
- Save report to `artifacts/alert_replay/YYYY-MM-DD.md` (mkdir -p if needed)
- Print report to stdout
- Print confirmation: `Saved: artifacts/alert_replay/YYYY-MM-DD.md`

---

## Implementation — `scripts/run_daily_pipeline.py`

Add step 2c after the existing step 2b (session_forensic). This step is fail-open:
if `replay_alerts.py` fails or finds no alerts, pipeline continues silently.

```python
# Step 2c: alert_replay (fail-open — no alerts on non-trading days)
step("2c/9", f"alert_replay for {today}")
replay_result = subprocess.run(
    [sys.executable, str(REPO / "scripts/replay_alerts.py"),
     "--date", today, "--symbol", "TSLA"],
    cwd=str(REPO),
    capture_output=True,
    text=True,
)
replay_path = REPO / f"artifacts/alert_replay/{today}.md"
if replay_result.returncode != 0:
    msg = f"  WARNING: replay_alerts failed (non-fatal): {replay_result.stderr.strip()}"
    print(msg, file=sys.stderr)
    log.write(msg + "\n")
elif replay_path.exists():
    print("  Alert replay complete.", flush=True)
```

In the Telegram delivery section (step 6), after sending daily_analysis, add:

```python
# Send alert replay if artifact exists
if replay_path.exists():
    replay_text = replay_path.read_text().strip()
    if replay_text and "No alerts found" not in replay_text:
        divider = (
            "\n\n"
            "────────────────────────────────────────────\n"
            "ALERT REPLAY\n"
            "────────────────────────────────────────────\n\n"
        )
        # Append to daily_analysis message or send separately
        send_telegram(replay_text, bot_token, chat_id, "alert_replay")
```

Send as a separate Telegram message (not appended to daily_analysis) — keeps
messages distinct and within the 4000-char limit independently.

---

## Tests

### `tests/core_os/db/test_alert_model.py`

```python
class TestAlertModel:
    def test_insert_and_query_round_trip(self, tmp_path):
        # Create in-memory engine, create tables, insert Alert, query back
        # Verify all fields round-trip correctly including None edge fields

    def test_multiple_alerts_same_timestamp_allowed(self, tmp_path):
        # Two alerts with same fired_at for same symbol — both persist (no UniqueConstraint)

    def test_dry_run_flag_stored(self, tmp_path):
        # dry_run=1 stored and retrieved correctly
```

Use an in-memory SQLite engine (`create_engine("sqlite:///:memory:")`), not `bars.db`.

### `tests/scripts/test_setup_detector.py` — add `TestAlertPersistence`

```python
class TestAlertPersistence:
    def test_persist_alert_writes_to_db(self, monkeypatch):
        # Patch SessionLocal with in-memory session
        # Call _persist_alert with a DetectedSetup and edge dict
        # Query in-memory db, assert 1 Alert row with correct fields

    def test_persist_alert_fail_open_on_db_error(self, monkeypatch):
        # Patch SessionLocal().add to raise Exception
        # Call _persist_alert — assert no exception raised (fail-open)
        # Assert function returns normally

    def test_persist_alert_none_edge_stored_as_null(self, monkeypatch):
        # Pass edge=None to _persist_alert
        # Assert edge_signal, expectancy, win_rate all NULL in db
```

### `tests/scripts/test_replay_alerts.py`

```python
class TestLoadAlerts:
    def test_returns_empty_when_no_rows(self, monkeypatch):
        # Monkeypatch SessionLocal to return empty query
        # Assert [] returned

    def test_filters_by_date_and_symbol(self, monkeypatch):
        # Insert 3 fake alerts (2 matching date/symbol, 1 different date)
        # Assert only 2 returned

class TestFindTriggerBarIndex:
    def test_exact_match(self):
        # bars[2]["ts"] == fired_at → returns 2

    def test_nearest_within_90s(self):
        # bars[2]["ts"] is 45s after fired_at → returns 2

    def test_no_match_beyond_90s(self):
        # All bars > 90s away → returns None

class TestSimulateReplay:
    def test_long_win(self):
        # LONG alert, exit bar close > entry → WIN, positive pnl

    def test_short_win(self):
        # SHORT alert, exit bar close < entry → WIN, positive pnl

    def test_no_trade_excluded(self):
        # Alert with recommendation="NO-TRADE" not included in results

    def test_exit_at_last_bar_when_insufficient(self):
        # trigger_idx + exit_bars > len(bars) → uses last bar as exit

    def test_no_trigger_bar_skips_alert(self):
        # _find_trigger_bar_index returns None → alert skipped in results

class TestFormatReplayReport:
    def test_empty_results_prints_no_alerts(self):
        # simulate_replay returns [] → report contains "No alerts"
        # (Note: format_replay_report receives empty list, not raw alerts)

    def test_summary_win_rate_calculation(self):
        # 2 WIN, 1 LOSS → "2/3 (67%)" in report
```

---

## Architecture Section — `context/project_status.md`

Add a new `## System Architecture` section immediately after the title/intro and
before the existing phase history. This is a living overview — updated every phase
that changes the system. Write it to reflect the state of the system **after WF22
is complete**.

The section should cover (in this order):

### 1. Overview (2-3 sentences)
What the system is: an autonomous trading intelligence OS running 24/7 on Mac Mini,
combining real-time market alerting, daily analysis, and a phase-governed agent SDK
that implements features headlessly.

### 2. Data Flow diagram (ASCII)
Show the end-to-end flow:
```
Schwab API
  ├── bars (1-min OHLCV) ──→ backfill_bars.py ──→ data/bars.db (bars table)
  └── fills (end-of-day) ──→ journal_import.py ──→ data/journal.xlsx
                                                         ↓
                                             journal_derive_trades.py
                                                         ↓
                                             data/journal.xlsx (trades_derived sheet)
                                                         ↓
                                             compute_edge_table.py
                                                         ↓
                                             artifacts/edge_table/edge_table.json

setup_detector.py (daemon, market hours)
  ├── reads bars.db (real-time bars via Schwab API)
  ├── reads edge_table.json
  ├── fires Telegram alerts (TRADE/NO-TRADE)
  └── writes data/bars.db (alerts table) ──→ replay_alerts.py ──→ artifacts/alert_replay/

run_daily_pipeline.py (launchd, 1:15 PM PST weekdays)
  ├── schwab_token_keepalive.py
  ├── run_daily_update.py (fills import + derive trades)
  ├── backfill_bars.py
  ├── journal_derive_trades.py (recompute tags with fresh bars)
  ├── /daily_analysis  ──→ artifacts/trading_analysis/YYYY-MM-DD.{json,md}
  ├── /session_forensic (if |net_pnl| ≥ $200) ──→ artifacts/session_forensic/
  ├── replay_alerts.py ──→ artifacts/alert_replay/YYYY-MM-DD.md
  ├── /weekly_analysis ──→ artifacts/weekly_analysis/
  ├── /monthly_analysis ──→ artifacts/monthly_analysis/
  ├── /morning_report  ──→ artifacts/morning_reports/
  └── Telegram delivery (all reports, every trading day)
```

### 3. Daemons (always-on, Mac Mini)
- **setup_detector.py** — polls Schwab API every 60s, 6:25–1:05 PM PST weekdays.
  Detects VWAP acceptance/rejection, range breakouts, VWAP reclaims. Sends Telegram
  with A7 edge data + TRADE/NO-TRADE recommendation. Persists every alert to
  `alerts` table in `bars.db`.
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
- `run_phase.py` — Agent SDK orchestrator; drives full phase lifecycle headlessly (phase_start → implement → pytest → phase_close)

### 5. Database (`data/bars.db`)
SQLAlchemy ORM + SQLite. Two tables:
- `bars` — 1-min OHLCV bars per symbol per date (unique on symbol+timestamp)
- `alerts` — every setup_detector alert that fired (pattern, direction, edge, recommendation, dry_run flag)

### 6. Key artifacts
- `artifacts/trading_analysis/YYYY-MM-DD.{json,md}` — daily analysis output
- `artifacts/session_forensic/YYYY-MM-DD.md` — deep session forensic (conditional)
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
- **WF22** — Alert Journal (alerts table + replay_alerts.py + Telegram delivery) ← current
- **A9** — Intraday Fills Daemon (polls Schwab orders every 60s; fills in system mid-session)
- **A10** — MCP Server (Claude queries bars.db + journal directly during planning sessions)
- **A11** — Journal SQLite Migration (journal.xlsx → SQLite; enables actual-vs-alert join)

---

## Governance update — Architecture section maintenance

Add to `context/project_status.md` governance note (near the top of the file):

> **Architecture section:** The `## System Architecture` section above is the living
> system overview. Every phase that adds a script, daemon, artifact, or pipeline step
> must update the relevant subsection as part of the same PR. Claude updates this
> automatically during phase_close.

Also update CLAUDE.md Phase governance checklist to add:
- [ ] If system architecture changed (new script/daemon/artifact/pipeline step),
      update `## System Architecture` in `context/project_status.md`

---

## Commit Plan

1. `feat(wf22): add Alert ORM model to core_os/db/models.py`
   - `core_os/db/models.py` only

2. `feat(wf22): persist fired alerts to SQLite in setup_detector`
   - `scripts/setup_detector.py` only

3. `feat(wf22): add replay_alerts.py companion script with artifact output`
   - `scripts/replay_alerts.py` only

4. `feat(wf22): wire replay_alerts into daily pipeline with Telegram delivery`
   - `scripts/run_daily_pipeline.py` only

5. `test(wf22): alert model round-trip and setup_detector persistence tests`
   - `tests/core_os/db/test_alert_model.py`
   - `tests/scripts/test_setup_detector.py` (TestAlertPersistence class added)

6. `test(wf22): replay_alerts unit tests`
   - `tests/scripts/test_replay_alerts.py`

7. `chore(wf22): update project_status, career docs`

---

## Verification

```bash
# All tests pass
pytest -q

# Specific new tests
pytest tests/core_os/db/test_alert_model.py -v
pytest tests/scripts/test_setup_detector.py::TestAlertPersistence -v
pytest tests/scripts/test_replay_alerts.py -v

# Dry-run during market hours — alerts should appear in alerts table
python scripts/setup_detector.py --symbol TSLA --dry-run

# After dry-run, verify rows stored:
python3 -c "
from core_os.db.engine import SessionLocal
from core_os.db.models import Alert
with SessionLocal() as s:
    rows = s.query(Alert).all()
    print(f'{len(rows)} alerts in db')
    for r in rows[-3:]:
        print(r)
"

# Replay today's alerts (run after setup_detector has fired at least one):
python scripts/replay_alerts.py --date $(date +%Y-%m-%d) --symbol TSLA
```

---

## Notes

- `dry_run=1` alerts ARE persisted. This is intentional — dry-run sessions produce
  useful replay data without sending real Telegram messages. Replay script includes
  all alerts regardless of dry_run flag.
- No Alembic migration needed — `Base.metadata.create_all(engine)` handles the new
  table at startup (same pattern as `bars` table).
- `replay_alerts.py` saves to `artifacts/alert_replay/YYYY-MM-DD.md` and prints to
  stdout. `run_daily_pipeline.py` sends this artifact to Telegram as a separate message
  after daily_analysis.
- Replay is skipped silently on non-trading days (no alerts → "No alerts found" string
  in artifact → pipeline does not send Telegram for that day).
- 100-share assumption for dollar P&L is hardcoded for simplicity. Future phases can
  add `--shares` flag.
- Actual vs. alert comparison (did you take the trade?) is deferred to A11 or a
  follow-on phase — requires journal data in SQLite.
