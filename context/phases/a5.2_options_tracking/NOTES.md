# Phase A5.2 — Options Tracking

## Objective

Add options net premium tracking to the dashboard. Options fills are already stored in
`fills_clean` (raw_spread=SINGLE for TOS, empty for future Schwab API options) but are
excluded from FIFO derivation. This phase makes options activity visible on the dashboard.

## Context / Constraints

- Options fills have raw_spread != 'STOCK' (SINGLE, VERTICAL, or empty for Schwab API)
- Full option contract symbols are NOT in the fills data (only underlying e.g. "TSLA")
  — proper per-contract FIFO is not possible without them
- Options prices in fills are quoted **per share** (TOS/Schwab convention)
  — multiply by qty × 100 to get total premium dollars per fill
- All-time options P&L: computed as cumulative (SELL - BUY) net premium across all fills
  — correct when no open options positions held (day trader assumption)
- Daily options net premium: cash flow for the most recent day with options activity
- TOS CSV fills have commission=None, fees=None for options; Schwab API fills will have values
- Label as "cash flow basis" in dashboard row labels — honest about methodology

## Recommended Implementation Path

### Step 1: Add `raw_spread` to the Fill dataclass

File: `domain/trading/journal/models.py`

Add `raw_spread: str | None = None` as an optional field to the `Fill` dataclass.
This is backward-compatible (default None); all existing code that constructs Fill
without raw_spread continues to work.

### Step 2: Populate raw_spread in fill_reader

File: `adapters/broker/tos/fill_reader.py`

In `read_fills()`, always find the raw_spread column (whether or not stock_only=True).
Store its value on each Fill object. This gives callers the ability to filter
by spread type without a second worksheet pass.

Look up the spread column at the top of `read_fills()` (unconditionally):
```python
spread_col = _find_col_by_header(ws, "raw_spread")
```
Then when building each Fill: `raw_spread=_cell(ws, row_idx, spread_col) if spread_col else None`

When stock_only=True, still filter out non-STOCK rows — the raw_spread field is informational only.

### Step 3: Compute options fills in run_daily_update.py

File: `scripts/run_daily_update.py`

After `fills = read_fills(wb[FILLS_SHEET_NAME], stock_only=True)`, add:

```python
all_fills_for_options = read_fills(wb[FILLS_SHEET_NAME], stock_only=False)
options_fills = [
    f for f in all_fills_for_options
    if f.symbol is not None
    and (f.raw_spread or "STOCK").upper() != "STOCK"
]
```

Pass to write_dashboard:
```python
write_dashboard(trades, wb, options_fills=options_fills)
```

Update print message:
```python
print(
    f"[3/3] Derive — Derived {len(trades)} trades from {len(fills)} stock fills."
    f" {len(options_fills)} options fills tracked. Dashboard updated."
)
```

### Step 4: Add options section to write_dashboard

File: `adapters/broker/tos/trade_export.py`

Change signature: `def write_dashboard(trades, wb, options_fills=None):`

After the existing rows list is fully built, append an Options section if options_fills
is non-empty:

```python
if options_fills:
    _HUNDRED = Decimal("100")
    options_net_all = 0.0
    options_contracts_all = 0
    options_daily: dict = {}

    for f in options_fills:
        if f.timestamp is None or f.price is None or f.quantity is None:
            continue
        premium = _q2(f.price * f.quantity * _HUNDRED)
        commission_val = _q2(f.commission) if f.commission is not None else 0.0
        fees_val = _q2(f.fees) if f.fees is not None else 0.0
        side_sign = 1 if (f.side or "").upper() == "SELL" else -1
        net = round(side_sign * premium - commission_val - fees_val, 2)
        day_key = f.timestamp.strftime("%Y-%m-%d")
        options_daily[day_key] = round(options_daily.get(day_key, 0.0) + net, 2)
        options_net_all = round(options_net_all + net, 2)
        options_contracts_all += int(f.quantity)

    latest_opts_day = max(options_daily.keys()) if options_daily else None
    latest_opts_pnl = options_daily[latest_opts_day] if latest_opts_day else 0.0
    latest_opts_label = (
        f"Options Latest Day Net Premium ({latest_opts_day})"
        if latest_opts_day else "Options Latest Day Net Premium"
    )

    rows.append((None, None))
    rows.append(("Options (cash flow basis)", None))
    rows.append(("Options Contracts Traded (all-time)", options_contracts_all))
    rows.append(("Options Net Premium (all-time)", options_net_all))
    rows.append((latest_opts_label, latest_opts_pnl))
```

Note: `Decimal` is already imported in `trade_export.py`. `_HUNDRED = Decimal("100")`
can be defined locally inside the if-block or as a module-level constant.
The `Fill` type import is not needed in trade_export.py — just use duck typing on
whatever is passed in `options_fills`.

## Tests

No new test files required. Verify the existing 251 tests still pass.

Optionally add 1–2 unit tests to `tests/adapters/broker/tos/test_trade_export.py` (if it exists)
or an appropriate test file, covering:
- `write_dashboard()` with options_fills=None produces no Options section
- `write_dashboard()` with a mock options fill produces the correct 3-row Options section

If adding tests would require significant test infrastructure that doesn't already exist,
skip them — the existing test suite already verifies backward compatibility.

## Acceptance Criteria

- [ ] `raw_spread` field added to Fill dataclass (domain/trading/journal/models.py)
- [ ] fill_reader populates raw_spread on every Fill regardless of stock_only mode
- [ ] `write_dashboard()` accepts `options_fills` parameter (default None, backward-compatible)
- [ ] Dashboard shows "Options (cash flow basis)" section with 3 rows when options fills present
- [ ] Dashboard shows Options Contracts Traded (all-time sum of fill quantities)
- [ ] Dashboard shows Options Net Premium (all-time net cash flow in dollars)
- [ ] Dashboard shows Options Latest Day Net Premium for most recent day with options activity
- [ ] `run_daily_update.py` passes options fills to write_dashboard
- [ ] Print message updated to show options fill count
- [ ] All 251 existing tests pass

## Out of Scope

- Per-contract FIFO (requires full option symbol — not in current fills data)
- Options in daily/weekly/monthly analysis artifacts (deferred)
- Expiration or assignment handling
- Options fills in trades_derived sheet

## Commit Plan

1. `feat(a5.2): add raw_spread field to Fill and populate in fill_reader`
2. `feat(a5.2): add options cash flow section to write_dashboard`
3. `feat(a5.2): pass options fills to write_dashboard in run_daily_update`
