# WF31 — Level Detection Engine

## Context

Algorithmic foundation for the daily trade plan. Reads bar data from `bars.db`, computes key price zones, scores by significance, identifies no-trade zones, and writes to `levels` and `market_state_signals` tables for WF32 and `setup_detector` to consume.

Also adds Gate 2 to `setup_detector` (level proximity check) and suppresses UNCERTAIN Telegram alerts — after this phase, every Telegram alert is TRADE-only and at a level. No noise.

This phase fully replaces the manual step of identifying levels from charts.

---

## Level Types Detected

**Session boundaries (absolute H/L — always included):**
- Prior day high (PDH) — previous session's absolute high
- Prior day low (PDL) — previous session's absolute low
- Prior day close (PDC) — previous session's closing price
- Prior week high — rolling 5-day max
- Prior week low — rolling 5-day min

**Intraday swing points (where price made decisions):**
- Intraday swing highs — local max with N-bar confirmation each side (significant turning points within the session, even if not the absolute high)
- Intraday swing lows — local min with N-bar confirmation each side
- Multi-touch zones — price areas tested 2+ times within ±0.15% band (often stronger than absolute H/L because they represent repeated acceptance/rejection)

**Reference levels:**
- VWAP — session VWAP
- Round numbers — nearest $1, $5, $10 to current price

---

## Zone Detection (not single prices)

Each level stored as a zone: `zone_low`, `zone_high`, `price_centroid`.

Zone width derived from multi-touch cluster band (±0.15% around the price centroid of all touches). PDH/PDL with single touches use ±0.10% default band width.

Example: price tested 182.40, 182.55, 182.48 → zone_low=182.27, zone_high=182.68, price_centroid=182.48

WF32 uses zone_low/zone_high in trade plan output ("push into 182.27–182.68") matching the ChatGPT zone format.

---

## Significance Scoring

Each level scored by:
- Touch count — more touches within zone band = higher score
- Recency weight — last 5 days weighted higher than older touches
- Type bonus — PDH/PDL always in candidate set regardless of touch count
- Round number small boost

Output: top 5 zones ranked by significance score. Each tagged with type, touch count, score, setup_types.

---

## is_tradeable Boolean (NOT no_trade)

Column name: `is_tradeable` (true = trade here, false = chop zone / avoid).

Chop zone detection: midpoint band between two adjacent levels where both sides have high touch count AND levels are within 2× ATR of each other. This band is flagged `is_tradeable=false`.

Goal: never trade the middle of a range. The system enforces this algorithmically.

---

## Market State Signals (computed for WF32)

Raw signals only — WF32 feeds these to Claude API for interpretation:

| Signal | Computation |
|---|---|
| `atr_expansion_ratio` | Today's range / 10-day avg range |
| `vwap_distance_pct` | (close - VWAP) / VWAP × 100 |
| `above_below_vwap` | ABOVE or BELOW |
| `prior_day_range_pct` | (PDH - PDL) / PDC × 100 |
| `prior_week_high` | Rolling 5-day max |
| `prior_week_low` | Rolling 5-day min |
| `prior_week_avg_range_pct` | Avg daily range % over last 5 days |
| `premarket_flush_level` | Lowest premarket price (null in EOD mode) |
| `premarket_reclaim_level` | Highest price after premarket flush |
| `premarket_direction` | UP / DOWN / FLAT vs prior close |
| `premarket_trap_detected` | true if flush + reclaim > 0.5% |

---

## Database Tables (bars.db via Alembic migrations)

**`levels` table:**
- id (Integer PK)
- date (Date) — trading date these levels apply to
- symbol (String)
- price_centroid (Float)
- zone_low (Float)
- zone_high (Float)
- level_type (String) — PDH/PDL/PDC/swing_high/swing_low/vwap/round_number/week_high/week_low
- touch_count (Integer)
- significance_score (Float)
- setup_types (String) — JSON array e.g. '["trap","breakout"]'
- is_tradeable (Boolean)
- premarket_status (String) — VALID/BROKEN/WATCH (null until premarket run)
- mode (String) — eod/premarket
- created_at (DateTime)
- updated_at (DateTime)

**`market_state_signals` table:**
- id (Integer PK)
- date (Date)
- symbol (String)
- mode (String) — eod/premarket
- atr_expansion_ratio (Float)
- vwap_distance_pct (Float)
- above_below_vwap (String)
- prior_day_range_pct (Float)
- prior_week_high (Float)
- prior_week_low (Float)
- prior_week_avg_range_pct (Float)
- premarket_flush_level (Float nullable)
- premarket_reclaim_level (Float nullable)
- premarket_direction (String nullable)
- premarket_trap_detected (Boolean nullable)
- created_at (DateTime)

---

## setup_detector Changes

### Gate 2 — Level Proximity Check
Added after Gate 1 (pattern edge) in the alert decision chain:

```
Alert fires at current_price
    ↓
Gate 1 (WF30): pattern_edge check — NEGATIVE_EDGE → hard block
    ↓
Gate 2 (WF31): query levels table for today's date + symbol
               Is current_price within any zone where:
               is_tradeable=true AND significance_score >= 2?
    ↓ no  → UNCERTAIN (stored in alerts table, NO Telegram)
    ↓ yes → proceed to recommendation
```

Minimum significance threshold: `significance_score >= 2` — requires at least 2 touches OR a PDH/PDL. Prevents low-confidence single-touch levels from passing Gate 2.

### Gate 1 Refinement (INSUFFICIENT_DATA vs NEGATIVE_EDGE)
Also applied in WF31 since setup_detector is already being modified:

- POSITIVE_EDGE + at level → TRADE → Telegram
- INSUFFICIENT_DATA + at level → UNCERTAIN (stored, no Telegram — data still building)
- NEGATIVE_EDGE → hard block regardless of level

### Telegram Suppression
- TRADE → send Telegram (only this)
- UNCERTAIN → store in alerts table silently, no Telegram
- NO-TRADE → drop silently

Every Telegram alert = actionable TRADE. Zero noise.

---

## Script: `scripts/compute_levels.py`

```bash
python scripts/compute_levels.py --mode eod [--symbol TSLA] [--dry-run]
python scripts/compute_levels.py --mode premarket [--symbol TSLA] [--dry-run]
```

**EOD mode (4:05 PM ET):**
- Reads daily_bars + today's 1-min bars from bars.db
- Computes all level zones + market state signals
- Writes to levels + market_state_signals tables
- Sends basic Telegram confirmation (full trade plan from WF32)

**Premarket mode (9:15 AM ET):**
- Reads premarket 1-min bars (4:00 AM–9:15 AM ET, already in bars.db via needExtendedHoursData=True)
- Updates premarket_status on each level (VALID/BROKEN/WATCH)
- Updates premarket signals in market_state_signals table
- Sends basic Telegram update

**Fail-open:** if bars.db has no data for today, log warning and exit cleanly. Never raises to launchd.

---

## Basic Telegram (WF31 only — full plan from WF32)

EOD:
```
📍 TSLA Levels — 2026-05-06
5 zones identified. Full trade plan sending now.

1. $182.27–$182.68  PDH  ★★★  3 touches
2. $178.85–$179.15  Swing high  ★★  2 touches
3. $175.20–$175.55  PDC  ★
4. $171.90–$172.10  Round number  ★
5. $168.30–$168.70  Prior week low  ★

🚫 No-trade: $178.00–$180.50
```

---

## launchd Plists

Two new plists in config/launchd/:
- `com.agentos.levels_eod.plist` → 4:05 PM ET weekdays
- `com.agentos.levels_premarket.plist` → 9:15 AM ET weekdays

Follow the same pattern as existing com.raheem.agentos.daily_update.plist.template — use absolute paths, StandardOutPath/StandardErrorPath to artifacts/logs/.

---

## Files to Create/Modify

- `scripts/compute_levels.py` — new
- `scripts/setup_detector.py` — add Gate 2 (level proximity, significance >= 2); Gate 1 refinement (INSUFFICIENT_DATA vs NEGATIVE_EDGE); UNCERTAIN Telegram suppression
- `alembic/versions/<hash>_add_levels_tables.py` — new migration (levels + market_state_signals tables)
- `config/launchd/com.agentos.levels_eod.plist` — new
- `config/launchd/com.agentos.levels_premarket.plist` — new
- `tests/scripts/test_compute_levels.py` — new
- `tests/scripts/test_setup_detector.py` — add Gate 2 tests, UNCERTAIN suppression tests
- `context/project_status.md` — WF31 section + System Architecture update
- 5 career docs

---

## Acceptance Criteria

- [ ] `--mode eod` reads bars.db, computes top 5 zones with zone_low/zone_high, writes to levels table, writes market_state_signals, sends basic Telegram
- [ ] `--mode premarket` reads premarket bars, updates premarket_status and premarket signals in DB, sends Telegram update
- [ ] PDH/PDL always in candidate set regardless of touch count
- [ ] Zones stored as zone_low/zone_high/price_centroid — never single prices
- [ ] Multi-touch scoring: zones with more touches rank higher than single-touch absolute H/L
- [ ] Chop zones flagged is_tradeable=false (midpoint between adjacent levels within 2× ATR)
- [ ] Gate 2 in setup_detector: alert only proceeds if price within zone where is_tradeable=true AND significance_score >= 2
- [ ] Gate 1 refinement: INSUFFICIENT_DATA falls through to tag edge; NEGATIVE_EDGE hard blocks
- [ ] UNCERTAIN alerts stored in alerts table but NEVER sent to Telegram
- [ ] Two launchd plists in config/launchd/
- [ ] `pytest -q` passes
- [ ] Career docs updated (5 files)
- [ ] System Architecture section updated in project_status.md

---

## Post-Merge Steps (Mac Mini)

After merging and pulling on Mini:
1. `alembic upgrade head` — creates levels + market_state_signals tables
2. `launchctl unload ~/Library/LaunchAgents/com.agentos.setup_detector.plist && launchctl load ~/Library/LaunchAgents/com.agentos.setup_detector.plist` — picks up Gate 2 + Telegram suppression
3. Install new launchd plists for levels_eod and levels_premarket
4. First EOD run will populate levels table; first premarket run will update statuses

---

## Out of Scope (future phases)

- WF32: AI trade plan generation (Claude API) — reads from levels + market_state_signals tables
- A12: automated trader daemon
- Multi-symbol support
- Scale-in logic
