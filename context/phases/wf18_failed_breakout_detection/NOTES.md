# WF18 — Failed Breakout Detection

## Context

WF17 added `detect_range_breakout()` which fires a LONG or SHORT alert when price closes
0.1% above/below the session high/low. A "breakout trap" occurs when price breaks out,
then quickly reverses back through the breakout level — trapping traders who entered on
the momentum. This is a pattern the user actively trades (confirmed April 17, 2026).

The `tag_engine` already has `acceptance_type = "failed_breakout"` as a historical tag,
so the A7 edge table has data for this pattern. The detection logic just doesn't exist
in `setup_detector.py` yet.

**WF-track phase.** No changes to `domain/`, `adapters/`, `core_os/`, or `schemas/`.

---

## What to Build

### 1. New function in `scripts/setup_detector.py`

Add `detect_failed_breakout(bars, recent_alerts)` immediately after `detect_range_breakout`.

**Logic:**
- Scan `recent_alerts` for any `range_breakout` key (LONG or SHORT) that fired within
  the last `COOLDOWN_BARS` bar indices
- For each recent LONG breakout at level L: if current bar's close < L → fire SHORT
  `failed_breakout` alert
- For each recent SHORT breakout at level L: if current bar's close > L → fire LONG
  `failed_breakout` alert
- Only fires once per breakout event (use its own dedup key so it doesn't collide
  with the original breakout key)

**`DetectedSetup` fields for a failed breakout:**
```python
DetectedSetup(
    pattern_type="failed_breakout",
    direction="SHORT",           # opposite of original breakout
    reference_level=L,           # same level as the original breakout
    current_price=current_bar["close"],
    trigger_bar_ts=current_bar["ts"],
    location_tag="range_high",   # same as original (range_high for LONG trap, range_low for SHORT trap)
    acceptance_type="failed_breakout",  # matches tag_engine value — A7 edge lookup will hit
    setup_tag="failed_breakout",
    market_state="",             # filled in by detect_setups()
    auction_state="",            # filled in by detect_setups()
)
```

**Dedup key:** `("failed_breakout", direction, level_bucket)` — distinct from
`("range_breakout", ...)` so both alerts can fire from the same level.

**No separate reversal threshold needed** — closing back through the exact breakout
level is the signal. The original breakout required 0.1% above prior high; reverting
below that prior high (even by 1 cent) is the trap confirmation.

### 2. Wire into `detect_setups()`

```python
def detect_setups(bars, vwap, market_state, auction_state, recent_alerts=None):
    ...
    setups.extend(detect_failed_breakout(bars, recent_alerts or {}))
    ...
```

Pass `recent_alerts` from `main()` into `detect_setups()`. Update the call site in
`main()` accordingly.

### 3. Alert format — add `failed_breakout` to `format_alert()`

Add to `pattern_labels` dict:
```python
"failed_breakout": "Failed Breakout (Trap)",
```

Add to `level_labels` dict — same as existing `range_high`/`range_low` labels.

The alert body is identical to other setups. The `acceptance_type = "failed_breakout"`
already gets a ✓ checkmark in the Accept row (line 472 of current code checks for
`"failed_breakout"` in the accepted list).

Example alert:
```
⚡ TSLA Setup — 08:31 PST

Pattern:  Failed Breakout (Trap) (SHORT)
Prior high: $389.20
Current:  $388.75 (-0.11%)

Location:  range_high       ✓
Structure: trend            ✓
Accept:    failed_breakout  ✓
Volatility: trend           ✓

A7 Edge: E=-$4.20  WR=38.2%  n=24
Signal: NEGATIVE_EDGE

→ NO-TRADE
Reason: edge signal negative
```

### 4. New test class in `tests/scripts/test_setup_detector.py`

Add `TestDetectFailedBreakout` class after `TestDetectRangeBreakout`:

```python
class TestDetectFailedBreakout:
    def _make_bars(self, closes, high_override=None):
        """Helper: build synthetic bar list."""
        ...

    def test_long_breakout_trap_fires_short(self):
        # Set up recent_alerts with a LONG range_breakout at level=368.10
        # Current bar closes at 367.90 (below 368.10)
        # → SHORT failed_breakout setup returned

    def test_short_breakout_trap_fires_long(self):
        # Symmetric: SHORT breakout at 362.00, close at 362.50 → LONG failed_breakout

    def test_no_alert_without_prior_breakout(self):
        # recent_alerts is empty → []

    def test_no_alert_if_price_holds_above_level(self):
        # LONG breakout at 368.10, current close = 368.50 (still above) → []

    def test_failed_breakout_dedup_key_distinct_from_breakout(self):
        # Confirm ("failed_breakout", "SHORT", bucket) != ("range_breakout", "LONG", bucket)
        # so both can coexist in recent_alerts without colliding

    def test_no_alert_if_breakout_outside_cooldown_window(self):
        # breakout fired at bar_index=0, check at bar_index=11 (> COOLDOWN_BARS=10) → []
```

---

## Backlog update (first commit on this branch)

Add to `context/project_status.md` WF-deferred section:
- ~~**WF18 — Failed Breakout Detection**~~ — add as a phase stub (PLANNED), then mark
  COMPLETE when implemented. Place between WF17-HF2 and the A-track section.

Add WF18 phase section to `context/project_status.md` immediately after WF17-HF2:

```
## Phase WF18 – Failed Breakout Detection (COMPLETE)

Objective:
Detect breakout traps in real-time: when a range_breakout alert fires and price
subsequently reverses back through the breakout level, fire a failed_breakout alert
in the opposite direction. Pattern the user actively trades.

Scope:
- `scripts/setup_detector.py` — add detect_failed_breakout(); wire into detect_setups()
- `tests/scripts/test_setup_detector.py` — TestDetectFailedBreakout class (6 tests)

Out of Scope:
- No changes to domain/, adapters/, core_os/, or schemas/
- No launchd changes

Acceptance Criteria:
- [ ] detect_failed_breakout() fires SHORT alert when LONG breakout reverses through level
- [ ] detect_failed_breakout() fires LONG alert when SHORT breakout reverses through level
- [ ] No alert fires without a prior range_breakout in recent_alerts
- [ ] Failed breakout dedup key distinct from range_breakout key
- [ ] pytest tests/scripts/test_setup_detector.py passes (including new TestDetectFailedBreakout)
- [ ] pytest -q passes (full suite)
- [ ] Career docs updated (all 5 files)
- [ ] Phase marked COMPLETE
```

---

## Files to Modify

- `scripts/setup_detector.py` — add `detect_failed_breakout()`, update `detect_setups()` signature, update `format_alert()` pattern labels
- `tests/scripts/test_setup_detector.py` — add `TestDetectFailedBreakout` class
- `context/project_status.md` — WF18 phase section + backlog entry
- `career/case_study_log.md` — WF18 entry
- `career/resume.md` — WF18 entry
- `career/resume_executive.md` — WF18 entry
- `career/client_proposal.md` — WF18 entry
- `career/client_proposal_executive.md` — WF18 entry

---

## Verification

```bash
pytest tests/scripts/test_setup_detector.py -v
# Expected: all existing tests pass + TestDetectFailedBreakout (6 new tests)

pytest -q
# Expected: 397+ tests passing

# Dry-run smoke test (synthetic):
python3 -c "
from scripts.setup_detector import detect_failed_breakout, AlertRecord, _make_dedup_key
from datetime import datetime

# Simulate a prior LONG breakout at 368.10
recent = {
    ('range_breakout', 'LONG', 368.0): AlertRecord(
        dedup_key=('range_breakout', 'LONG', 368.0),
        bar_index_at_alert=5,
        reference_level=368.10,
    )
}
# Bar that closes below the breakout level
bar = {'open': 368.20, 'high': 368.30, 'low': 367.80, 'close': 367.90,
       'volume': 50000, 'ts': datetime(2026, 4, 21, 8, 31)}
setups = detect_failed_breakout([bar], recent, bar_index=6)
assert len(setups) == 1
assert setups[0].direction == 'SHORT'
assert setups[0].pattern_type == 'failed_breakout'
print('detect_failed_breakout: OK')
"
```

---

## Autonomous Execution Sequence

1. Backlog update commit (WF18 phase section in project_status.md)
2. Implement `detect_failed_breakout()` in `scripts/setup_detector.py`
3. Update `detect_setups()` to accept and pass `recent_alerts`
4. Update `format_alert()` pattern labels
5. Add `TestDetectFailedBreakout` to `tests/scripts/test_setup_detector.py`
6. Run `pytest -q` — must pass
7. Update all 5 career docs
8. Mark WF18 COMPLETE in `context/project_status.md`
9. `/pr --no-tests` → push → `gh pr create`
