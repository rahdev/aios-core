# WF34 — Plan-Zone Alert Monitor

## Objective

Create a real-time daemon (`plan_monitor.py`) that polls the Schwab API every 60 seconds
during market hours, loads today's AI-generated trade plan from the `trade_plans` database
table, and fires a Telegram TRADE alert when the current TSLA price enters any setup zone.

This solves the core gap from WF31–WF33: `setup_detector` fires on algorithmic pattern
detection (VWAP crosses, range breakouts) and often returns zero alerts even when price
approaches a planned level. `plan_monitor` monitors the specific zones already identified
by the WF32 AI trade plan, guaranteeing an alert when price reaches a level the human
has already reviewed.

---

## Background

- WF32 generates a trade plan with 1–3 ranked setups (PRIMARY, SECONDARY, TERTIARY).
  Each setup has: `rank`, `direction` (LONG|SHORT), `zone_low`, `zone_high`, `entry_type`,
  `stop`, `target_1`, `target_2`.
- WF33 validated positive EV for the zones: break-even at 20% win rate; observed ~33%.
- `setup_detector` accumulates pattern data but is not triggered by zone approaches.
- `plan_monitor` is additive — it does not replace `setup_detector`.

---

## Scope

### New file: `scripts/plan_monitor.py`

**Startup sequence:**
1. Check `config/STOP_TRADING` — abort immediately if present (kill switch invariant).
2. Load env: `SCHWAB_CLIENT_ID`, `SCHWAB_CLIENT_SECRET`, `SCHWAB_REFRESH_TOKEN`,
   `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `TRADING_SYMBOL` (default: `TSLA`).
3. Initialize `SchwabOAuthClient` + `SchwabApiClient` (same pattern as `setup_detector`).
4. Determine today's trading date (PST-aware: use `date.today()` — Mini is always PST).
5. Load today's trade plan from `trade_plans` table:
   - Query: `symbol=TRADING_SYMBOL, date=today` — prefer `mode='eod'` over `mode='premarket'`
     (eod plan is more accurate; premarket is fallback).
   - If no plan found: log "no trade plan for {date} — skipping alerts" and poll again
     next minute (do not exit; plan may be generated during premarket).
6. Parse `setups_json` → list of setup dicts. Filter: only setups where
   `direction in ('LONG', 'SHORT')` and `zone_low` + `zone_high` are non-null.

**Poll loop (every 60 seconds, 6:30 AM – 1:00 PM PST):**
1. Fetch latest 1-min bars via `fetch_latest_bars()` (reuse logic from `setup_detector`).
   Use the most recent bar's `close` as `current_price`.
2. Skip if no bars returned (market not open yet or API error).
3. For each setup (in rank order: PRIMARY first):
   a. Compute `proximity_buffer = zone_high * PROXIMITY_PCT` (default 0.003 = 0.3%).
   b. Check: `zone_low - proximity_buffer <= current_price <= zone_high + proximity_buffer`.
   c. If within zone AND this setup_id (rank + zone_low) not in `_alerted_today`:
      - Fire Telegram alert (format below).
      - Add to `_alerted_today` set.
4. Re-check STOP_TRADING at top of each poll cycle.
5. Reload trade plan once per day at 6:30 AM PST (plan may have been regenerated overnight).

**Exit condition:** When `_et_minutes(now) >= MARKET_CLOSE_MIN_ET` (1:00 PM PST), log
"market close — exiting" and sys.exit(0). launchd will restart it tomorrow.

**Constants:**
```python
PROXIMITY_PCT       = 0.003    # 0.3% buffer around zone edges
POLL_INTERVAL_SEC   = 60
MARKET_OPEN_MIN_ET  = 9 * 60 + 30   # 6:30 AM PST
MARKET_CLOSE_MIN_ET = 16 * 60        # 1:00 PM PST
```

Use `_et_minutes()` from `backtest_levels.py` for DST-correct PST↔ET conversion:
```python
from scripts.backtest_levels import _et_minutes, MARKET_OPEN_MIN_ET, MARKET_CLOSE_MIN_ET
```

**Telegram alert format:**
```
🎯 PLAN ZONE ALERT — PRIMARY
SHORT Fade @ $421.00–$422.00
Current: $421.50
Stop: $424.00
T1: $411.00 | T2: $404.00
2026-05-19 09:47 PST
```

Use emoji 🎯 for PRIMARY, 🔶 for SECONDARY, 🔹 for TERTIARY.

**Deduplication:**
- `_alerted_today: set[str]` — keyed by `f"{rank}:{zone_low:.2f}"`.
- Resets at script startup (once per day with launchd).
- One alert per setup per session. Max 3 alerts/day (one per rank).

**Logging:**
- Use `_log(msg, error=False)` with `HH:MM:SS` timestamp prefix (same as other daemons).
- Log each poll: `[HH:MM:SS] price=$421.50 — no zone touch`.
- Log zone touches whether alerted or suppressed (dedup).

**OAuth error handling:**
- On `OAuthError`: log + send one Telegram error alert (same pattern as `setup_detector`).
- On general exception: log and continue polling (fail-open for transient errors).

---

### New file: `config/launchd/com.raheem.agentos.plan_monitor.plist`

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.raheem.agentos.plan_monitor</string>
  <key>ProgramArguments</key>
  <array>
    <string>/Users/rmac/agentos/core-agent-os/.venv/bin/python</string>
    <string>/Users/rmac/agentos/core-agent-os/scripts/plan_monitor.py</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>/usr/local/bin:/usr/bin:/bin</string>
    <key>HOME</key>
    <string>/Users/rmac</string>
    <key>PYTHONUNBUFFERED</key>
    <string>1</string>
  </dict>
  <key>StartCalendarInterval</key>
  <array>
    <dict>
      <key>Hour</key>
      <integer>14</integer>
      <key>Minute</key>
      <integer>30</integer>
      <key>Weekday</key>
      <integer>1</integer>
    </dict>
    <dict>
      <key>Hour</key>
      <integer>14</integer>
      <key>Minute</key>
      <integer>30</integer>
      <key>Weekday</key>
      <integer>2</integer>
    </dict>
    <dict>
      <key>Hour</key>
      <integer>14</integer>
      <key>Minute</key>
      <integer>30</integer>
      <key>Weekday</key>
      <integer>3</integer>
    </dict>
    <dict>
      <key>Hour</key>
      <integer>14</integer>
      <key>Minute</key>
      <integer>30</integer>
      <key>Weekday</key>
      <integer>4</integer>
    </dict>
    <dict>
      <key>Hour</key>
      <integer>14</integer>
      <key>Minute</key>
      <integer>30</integer>
      <key>Weekday</key>
      <integer>5</integer>
    </dict>
  </array>
  <key>StandardOutPath</key>
  <string>/Users/rmac/agentos/core-agent-os/artifacts/logs/plan_monitor.log</string>
  <key>StandardErrorPath</key>
  <string>/Users/rmac/agentos/core-agent-os/artifacts/logs/plan_monitor.err</string>
  <key>WorkingDirectory</key>
  <string>/Users/rmac/agentos/core-agent-os</string>
  <key>RunAtLoad</key>
  <false/>
  <key>KeepAlive</key>
  <false/>
</dict>
</plist>
```

Note: On macOS, `StartCalendarInterval` is evaluated in the machine's local timezone by default.
Set `Hour=6, Minute=30` in local time — launchd fires at 6:30 AM Pacific year-round, handling
PST/PDT transitions automatically. No seasonal UTC hour changes are needed.

---

### New file: `tests/scripts/test_plan_monitor.py`

Unit tests — no live DB or API calls.

**Test `is_in_zone()`:**
- LONG setup: price within buffer → returns True
- LONG setup: price above zone + buffer → returns False
- SHORT setup: price within buffer → returns True
- SHORT setup: price below zone - buffer → returns False
- Price exactly at zone edge → returns True (boundary inclusive)
- `proximity_pct=0.0` → only True when price exactly in zone

**Test `load_today_plan()`** (mock DB session):
- Returns eod plan when both eod + premarket exist (eod preferred)
- Returns premarket plan when only premarket exists
- Returns None when no plan for today

**Test `build_alert_key()`:**
- Returns consistent key for same rank + zone_low
- Different zone_low → different keys

**Test deduplication logic (`should_alert()`):**
- First call → True (not yet alerted)
- Second call same setup → False (already in _alerted_today)
- Different setup → True

---

## Files to Create/Modify

- `scripts/plan_monitor.py` — NEW daemon (kill switch, DB load, poll loop, Telegram)
- `config/launchd/com.raheem.agentos.plan_monitor.plist` — NEW launchd job (6:30 AM PDT)
- `tests/scripts/test_plan_monitor.py` — NEW unit tests
- `context/project_status.md` — mark WF34 (IN PROGRESS), update system architecture

---

## Acceptance Criteria

- [ ] `plan_monitor.py` starts, loads today's trade plan from DB, logs "loaded N setups for YYYY-MM-DD"
- [ ] When current price enters a setup zone (within 0.3% buffer), fires Telegram alert with rank, direction, zone, stop, targets
- [ ] Each setup fires at most once per session (dedup by rank + zone_low key)
- [ ] If no trade plan exists for today, logs and skips (does not crash)
- [ ] Kill switch (`config/STOP_TRADING`) checked at startup and each poll cycle
- [ ] Exits cleanly at 1:00 PM PST
- [ ] `com.raheem.agentos.plan_monitor.plist` installed on Mini, fires at 6:30 AM PDT weekdays
- [ ] `pytest -q` passes
- [ ] Career docs updated (5 files)

---

## Autonomous Execution Sequence

1. `git checkout develop && git pull && git checkout -b feature/phase-wf34-plan-monitor`
2. Write spec → `python scripts/run_phase.py --phase WF34 --spec-file context/phases/wf34_plan_monitor/NOTES.md`
3. Agent autonomously: implements, tests, career docs, COMPLETE, /pr, push, `gh pr create`
4. **Human:** review PR on GitHub, click Merge
5. `/promote` (integration→develop PR, feature branch deleted)
6. **Human:** merge promotion PR on GitHub
7. `/promote_done` (git checkout develop && git pull && pytest -q)
8. On Mac Mini: `git pull && launchctl load ~/Library/LaunchAgents/com.raheem.agentos.plan_monitor.plist`
9. Monitor next trading day — confirm Telegram alert fires when price touches a setup zone
