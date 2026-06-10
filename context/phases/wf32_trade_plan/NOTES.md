# WF32 — AI Trade Plan Generation

## Context

WF31 writes key price zones and market state signals to bars.db. WF32 consumes
that data, calls the Claude Haiku API once per day, generates a structured trade
plan, validates against a JSON schema, stores in a new `trade_plans` table, and
sends a Telegram message. This replaces the manual ChatGPT chart submission
workflow. Every output is schema-validated — invalid Claude response = no
Telegram, logged error, fail-closed.

Two Telegrams per trading day:
- EOD trade plan (1:10 PM PT, 5 min after levels_eod)
- Premarket update (6:20 AM PT, 5 min after levels_premarket)

---

## Script: `scripts/generate_trade_plan.py`

```bash
python scripts/generate_trade_plan.py --mode eod [--symbol TSLA] [--dry-run]
python scripts/generate_trade_plan.py --mode premarket [--symbol TSLA] [--dry-run]
```

**EOD mode (1:10 PM PT):**
- Reads levels table for today's persist_date (tomorrow's trading date)
- Reads market_state_signals for same date/symbol/mode=eod
- Builds structured prompt with all level zones + market signals + trading rules
- Calls Claude Haiku API (claude-haiku-4-5-20251001)
- Validates response against schemas/trade_plan.json
- Writes to trade_plans table
- Sends Telegram trade plan

**Premarket mode (6:20 AM PT):**
- Reads levels table for today (already written by levels_eod yesterday)
- Reads premarket market_state_signals (mode=premarket, updated by levels_premarket)
- Generates updated plan incorporating premarket action
- Updates trade_plans table (mode=premarket)
- Sends Telegram premarket update

**Fail-closed:**
- No levels in DB for today → log warning, exit cleanly
- Claude API error → log error, exit cleanly, no Telegram
- Schema validation failure → log error, exit cleanly, no Telegram
- Kill switch active → abort immediately

**--dry-run:**
- Uses a fixture input instead of reading DB
- Prints prompt and plan to stdout
- No API call, no DB write, no Telegram

---

## Claude API Integration

Model: `claude-haiku-4-5-20251001`
Auth: `ANTHROPIC_API_KEY` from `.env`
Max tokens: 1500 output
Temperature: 0 (deterministic)

The prompt includes:
- System: trading rules (max 3 trades/day, $250 max loss, Fade/Pullback only,
  never trade chop, trap and breakout setups only)
- User: structured JSON of market_state_signals + all level zones
- User: instruction to return valid JSON matching trade_plan schema

Use prompt caching (cache_control on system prompt) to reduce cost on repeated
daily runs.

---

## Trade Plan Schema (`schemas/trade_plan.json`)

```json
{
  "market_state": "string (one sentence classification)",
  "market_state_detail": "string (2-3 sentences: what happened + what to expect)",
  "prior_week_context_shift": "string (how today differs from last week)",
  "setups": [
    {
      "rank": "PRIMARY|SECONDARY|TERTIARY",
      "zone_low": "float",
      "zone_high": "float",
      "level_type": "string",
      "direction": "LONG|SHORT",
      "setup_type": "trap|breakout|rejection",
      "entry_type": "Fade|Pullback",
      "entry_trigger": "string (specific price action condition)",
      "stop": "float",
      "target_1": "float",
      "target_2": "float",
      "notes": "string (optional)"
    }
  ],
  "no_trade_zone_low": "float",
  "no_trade_zone_high": "float",
  "no_trade_reason": "string",
  "opening_scenarios": {
    "open_high": "string",
    "open_low": "string",
    "gap_scenario": "string"
  },
  "key_shift": "string (what changed from prior plan — especially premarket)"
}
```

Entry type terminology:
- **Fade** = entering against a move into a level (price runs into PDH, fade the move short)
- **Pullback** = trend continuation after level break and retest
- NEVER use "Responsive" — always "Fade"

---

## Telegram Format

**EOD (1:10 PM PT):**
```
📊 TSLA Trade Plan — 2026-05-07

Market: [market_state]
[market_state_detail]

Context shift: [prior_week_context_shift]

── Setups ──────────────────────────
PRIMARY — LONG Fade @ $388.42–$389.58
  Trigger: [entry_trigger]
  Stop: $386.50  Target: $393 / $397

SECONDARY — SHORT Breakout @ $401.43–$402.64
  Trigger: [entry_trigger]
  Stop: $403.50  Target: $397 / $392

TERTIARY — [setup]

🚫 No-trade: $390.80–$393.01
   [no_trade_reason]

── Opening Scenarios ───────────────
▲ Open high: [open_high]
▼ Open low:  [open_low]
⚡ Gap:       [gap_scenario]
```

**Premarket (6:20 AM PT):**
```
🌅 TSLA Premarket Update — 2026-05-07

Key shift: [key_shift]

[Updated primary setup if changed]
[Premarket flush/reclaim levels if trap detected]
```

---

## Database Table: `trade_plans`

```
id              INTEGER PK
date            String  (trading date the plan applies to)
symbol          String
mode            String  (eod/premarket)
market_state    String
market_state_detail String
prior_week_context_shift String
setups_json     String  (JSON array of setup dicts)
opening_scenarios_json String
no_trade_zone_low  Float nullable
no_trade_zone_high Float nullable
no_trade_reason    String nullable
key_shift          String nullable
raw_claude_response String (full API response for audit)
created_at      DateTime
```

---

## Automated Bar Fetch Job

New launchd job: `com.raheem.agentos.schwab_fetch_bars.plist`

Fires twice daily on weekdays:
- **1:00 PM PT** — fetches full regular session bars after market close
- **6:10 AM PT** — fetches premarket bars (4:00 AM–6:10 AM PT window)

Runs: `schwab_fetch_bars.py --date <today>` then `migrate_bars_to_sqlite.py`

Since `intraday_fills` fix is in place, no `--symbols` flag needed — symbols are
auto-detected from fills_daemon's real-time data.

This ensures bars.db is populated before:
- `levels_eod` fires at 1:05 PM PT (5 min gap)
- `levels_premarket` fires at 6:15 AM PT (5 min gap)

Script should run both commands sequentially. Create a small shell wrapper or
inline both commands in the plist ProgramArguments using a shell -c invocation.

Paths (pre-filled, no placeholders):
- Python: `/Users/rmac/agentos/core-agent-os/.venv/bin/python`
- Repo: `/Users/rmac/agentos/core-agent-os`

---

## Plist Fixes (same PR)

Rename and update Label in both WF31 plists:
- `com.agentos.levels_eod.plist` → `com.raheem.agentos.levels_eod.plist`
  Label: `com.agentos.levels_eod` → `com.raheem.agentos.levels_eod`
- `com.agentos.levels_premarket.plist` → `com.raheem.agentos.levels_premarket.plist`
  Label: `com.agentos.levels_premarket` → `com.raheem.agentos.levels_premarket`

All four new/fixed plists use pre-filled paths (no placeholders):
- ProgramArguments python: `/Users/raheem/agentos/core-agent-os/.venv/bin/python`
- WorkingDirectory: `/Users/raheem/agentos/core-agent-os`

New plists:
- `com.raheem.agentos.trade_plan_eod.plist` — 1:10 PM PT (Hour=13, Minute=10) weekdays
- `com.raheem.agentos.trade_plan_premarket.plist` — 6:20 AM PT (Hour=6, Minute=20) weekdays

---

## Files to Create/Modify

- `scripts/generate_trade_plan.py` — new
- `schemas/trade_plan.json` — new
- `alembic/versions/<hash>_add_trade_plans_table.py` — new migration
- `core_os/db/models.py` — add TradePlan ORM model
- `config/launchd/com.raheem.agentos.trade_plan_eod.plist` — new
- `config/launchd/com.raheem.agentos.trade_plan_premarket.plist` — new
- `config/launchd/com.raheem.agentos.schwab_fetch_bars.plist` — new (fires 1:00 PM PT + 6:10 AM PT)
- `config/launchd/com.raheem.agentos.levels_eod.plist` — renamed + Label fixed
- `config/launchd/com.raheem.agentos.levels_premarket.plist` — renamed + Label fixed
- `config/launchd/com.agentos.levels_eod.plist` — deleted
- `config/launchd/com.agentos.levels_premarket.plist` — deleted
- `tests/scripts/test_generate_trade_plan.py` — new
- `context/project_status.md` — WF32 section + System Architecture update
- 5 career docs

---

## Acceptance Criteria

- [ ] `--mode eod` reads levels + market_state_signals from DB, calls Claude Haiku API, validates schema, writes to trade_plans table, sends Telegram
- [ ] `--mode premarket` reads premarket signals, generates updated plan, sends Telegram
- [ ] Schema validation: invalid Claude response → no Telegram, logged error
- [ ] Fail-closed: no levels in DB → log warning, exit cleanly
- [ ] `--dry-run` prints plan without API call, DB write, or Telegram
- [ ] Entry type is Fade or Pullback — never "Responsive"
- [ ] Prompt caching on system prompt (cache_control)
- [ ] `raw_claude_response` stored in trade_plans for audit
- [ ] Kill switch check at entry
- [ ] WF31 plists renamed to `com.raheem.agentos.*` with Label fixed
- [ ] New plists have pre-filled paths (no `__VENV_PYTHON__` or `__REPO_ROOT__` placeholders)
- [ ] `com.raheem.agentos.schwab_fetch_bars.plist` fires at 1:00 PM PT and 6:10 AM PT; runs fetch + migrate sequentially
- [ ] `pytest -q` passes
- [ ] Career docs updated (5 files)
- [ ] System Architecture section updated in project_status.md

---

## Post-Merge Steps (Mac Mini)

1. `git pull`
2. `alembic upgrade head` — creates trade_plans table
3. Add `ANTHROPIC_API_KEY` to `.env`
4. Uninstall old WF31 plists, install renamed ones:
   ```bash
   launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.agentos.levels_eod.plist
   launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.agentos.levels_premarket.plist
   rm ~/Library/LaunchAgents/com.agentos.levels_eod.plist
   rm ~/Library/LaunchAgents/com.agentos.levels_premarket.plist
   cp config/launchd/com.raheem.agentos.levels_eod.plist ~/Library/LaunchAgents/
   cp config/launchd/com.raheem.agentos.levels_premarket.plist ~/Library/LaunchAgents/
   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.raheem.agentos.levels_eod.plist
   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.raheem.agentos.levels_premarket.plist
   ```
5. Install new trade plan plists:
   ```bash
   cp config/launchd/com.raheem.agentos.trade_plan_eod.plist ~/Library/LaunchAgents/
   cp config/launchd/com.raheem.agentos.trade_plan_premarket.plist ~/Library/LaunchAgents/
   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.raheem.agentos.trade_plan_eod.plist
   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.raheem.agentos.trade_plan_premarket.plist
   ```
6. Validate: `python scripts/generate_trade_plan.py --mode eod --dry-run`

---

## Autonomous Execution Sequence

1. `git checkout develop && git pull && git checkout -b feature/phase-wf32-trade-plan` ← DONE
2. Write spec → `python scripts/run_phase.py --phase WF32 --spec-file context/phases/wf32_trade_plan/NOTES.md` on Mac Mini in tmux
3. Agent autonomously: implements, tests, career docs, COMPLETE, /pr, push, `gh pr create`
4. **Human:** review PR on GitHub and click Merge
5. `/promote` (integration→develop PR, feature branch deleted)
6. **Human:** merge promotion PR on GitHub
7. `/promote_done` (git checkout develop && git pull && pytest -q)
