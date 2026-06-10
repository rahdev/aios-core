# WF30 — Alert Outcome Feedback Loop

## Context

`setup_detector` has fired 90 alerts total, all returning `UNCERTAIN` recommendation. The A7 edge engine returns `INSUFFICIENT_DATA` because it reads from `TradeRecord` (manual trades), which doesn't have enough samples per tag combination (minimum 20 required). Meanwhile, `replay_alerts.py` computes WIN/LOSS/FLAT outcomes for every alert but throws them away — outcomes are only written to markdown files, never stored in the database. The edge engine never learns from replay results.

**Why this blocks A12:** the automated trading system filters on `recommendation='TRADE'`. With all alerts `UNCERTAIN`, it would never fire. WF30 fixes the feedback loop so the edge engine can produce `TRADE` signals based on actual alert performance per `pattern_type`.

---

## Root Cause

```
Current broken flow:
  replay_alerts.py computes outcomes (WIN/LOSS/FLAT)
    → saves to artifacts/alert_replay/YYYY-MM-DD.md only
    → never writes back to alerts table
    → edge engine never sees historical performance

  setup_detector fires alert
    → queries edge_table.json (computed from TradeRecord)
    → TradeRecord has <20 samples per tag combo → INSUFFICIENT_DATA
    → recommendation = UNCERTAIN
```

---

## Fix Design

### Step 1: Store outcomes in alerts table

Add 4 nullable columns to `Alert` model + Alembic migration:

| Column | Type | Notes |
|--------|------|-------|
| `replay_outcome` | String nullable | `WIN` \| `LOSS` \| `FLAT` |
| `replay_pnl_per_share` | Float nullable | exit_price - entry_price (direction-adjusted) |
| `replay_pnl_dollar` | Float nullable | pnl_per_share × 100 |
| `replay_exit_price` | Float nullable | close of exit bar |

Nullable so existing 90 rows aren't broken. Updated by replay script after market close.

### Step 2: replay_alerts.py persists outcomes

After computing outcomes in `simulate_replay()`, update matching `Alert` rows in the DB:
```python
session.query(Alert).filter(Alert.id == alert["id"]).update({
    "replay_outcome": outcome,
    "replay_pnl_per_share": pnl_per_share,
    "replay_pnl_dollar": pnl_dollar,
    "replay_exit_price": exit_price,
})
```

Idempotent — re-running overwrites with same values. Skip alerts where no matching bar was found.

### Step 3: compute_pattern_edge() — new function

New function in `scripts/compute_edge_table.py` that reads from `alerts` table (where `replay_outcome IS NOT NULL`), grouped by `pattern_type + direction`:

```python
def compute_pattern_edge(session) -> dict:
    # Group alerts by pattern_type + direction
    # For each group with n >= MIN_PATTERN_SAMPLE (default 15):
    #   win_rate = wins / n
    #   expectancy = mean(replay_pnl_per_share)
    #   edge_signal = POSITIVE_EDGE | NEGATIVE_EDGE | UNCERTAIN
    # Save to artifacts/edge_table/pattern_edge.json
```

MIN_PATTERN_SAMPLE = 15 (lower than trade edge's 20 — alert data is more plentiful).

Edge signal logic (same thresholds as existing edge table):
- n < MIN_PATTERN_SAMPLE → INSUFFICIENT_DATA
- expectancy > 0 and win_rate > 0.5 → POSITIVE_EDGE
- expectancy < 0 and win_rate < 0.5 → NEGATIVE_EDGE
- otherwise → UNCERTAIN

### Step 4: setup_detector uses pattern edge

At startup, `setup_detector` loads `pattern_edge.json` alongside `edge_table.json`. When computing recommendation for an alert:

```
1. Check pattern_edge[pattern_type + direction]
   → if found with sufficient data: use pattern edge signal
2. Fall back to tag-based edge_table lookup
3. If neither: UNCERTAIN
```

Pattern edge takes priority because it directly measures historical performance of that exact pattern. Tag-based edge is a fallback using manual trade data.

The key in pattern_edge.json is `f"{pattern_type}_{direction}"` (e.g., `"breakout_LONG"`).

### Step 5: Backfill all 90 historical alerts

Add `--backfill` flag to `replay_alerts.py` that loops through all dates with alerts and persists outcomes. One-time run on Mac Mini after deployment:
```bash
python scripts/replay_alerts.py --backfill --since 2026-01-01
```

The `--backfill` flag queries the alerts table for all distinct fired_at dates >= since date, runs simulate_replay for each, and persists outcomes. After backfill, run `compute_edge_table.py` to generate `pattern_edge.json`.

---

## Files to Create/Modify

- `core_os/db/models.py` — add 4 nullable columns to `Alert` model
- `alembic/versions/<hash>_add_alert_outcome_columns.py` — new Alembic migration
- `scripts/replay_alerts.py` — persist outcomes to DB after simulate_replay(); add `--backfill` flag
- `scripts/compute_edge_table.py` — add `compute_pattern_edge()` function; save `pattern_edge.json`; call it in main()
- `scripts/setup_detector.py` — load `pattern_edge.json` at startup; check pattern edge before tag edge in make_recommendation()
- `tests/scripts/test_replay_alerts.py` — add tests for outcome persistence + backfill behavior
- `tests/scripts/test_compute_pattern_edge.py` — new file: pattern edge computation, MIN_SAMPLE guard, POSITIVE/NEGATIVE/UNCERTAIN logic

---

## Acceptance Criteria

- [ ] `Alert` model has `replay_outcome`, `replay_pnl_per_share`, `replay_pnl_dollar`, `replay_exit_price` columns (nullable)
- [ ] Alembic migration adds the 4 columns; existing rows unaffected (nullable)
- [ ] `replay_alerts.py` persists outcomes to DB after computing; idempotent on re-run
- [ ] `--backfill` flag loops all dates with alerts >= `--since` date and persists outcomes
- [ ] `compute_pattern_edge()` reads from alerts with outcomes; groups by `pattern_type + direction`; applies MIN_PATTERN_SAMPLE=15 guard; outputs `pattern_edge.json`
- [ ] `compute_edge_table.py` main() calls `compute_pattern_edge()` after existing edge table computation
- [ ] `setup_detector` loads `pattern_edge.json` at startup (fail-open if file missing)
- [ ] `setup_detector` checks pattern edge first, falls back to tag edge, falls back to UNCERTAIN
- [ ] `pytest -q` passes
- [ ] Career docs updated (5 files)
- [ ] `context/project_status.md` WF30 marked COMPLETE

---

## Key Constraints

- WF-track phase: do NOT touch `domain/`, `adapters/`, `core_os/` (except db/models.py for Alert columns), or `schemas/`
- Fail-open: if `pattern_edge.json` missing at startup, setup_detector continues with tag-based edge only
- Idempotent: re-running replay_alerts.py on same date overwrites with same values (no duplicates)
- The `--backfill` run happens on Mac Mini after deployment — NOTES.md must remind the user of this post-merge step
