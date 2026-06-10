# /session_forensic — Deep post-session forensic analysis

Generates a deep post-session analysis going beyond `/daily_analysis`:
intraday timeline, hourly breakdown, direction split, worst trades,
rule simulations, tag summary, and LLM-generated observations.

Saves to `artifacts/session_forensic/YYYY-MM-DD.md` and prints to screen.

**Accepted flag (optional):**
- `--date YYYY-MM-DD` — target date; defaults to today.

---

## Steps

### 1. Parse date argument

Extract `--date` from the arguments passed to this command.
- If not provided, use today's date in `YYYY-MM-DD` format.
- Validate the value matches `YYYY-MM-DD`. If invalid, stop:

```
Error: --date must be in YYYY-MM-DD format (e.g. --date 2026-03-13)
```

Store as `TARGET_DATE` for all subsequent steps.

---

### 2. Compute forensic data (Python via Bash)

Run the following via the Bash tool, substituting `TARGET_DATE`:

```bash
python scripts/session_forensic.py --date __TARGET_DATE__ --json
```

Capture stdout as JSON. If the output contains `"no_trades": true`, print:
```
No trades found for TARGET_DATE.
```
and stop.

If the script fails or outputs `{"error": ...}`, print the error and stop.

Parse the JSON into a `data` object. Key fields:
- `data.date`, `data.net_pnl`, `data.trade_count`, `data.result`
- `data.timeline` — peak, low, drawdown_begins, hard_stop_crossing
- `data.hourly_breakdown` — list of hourly windows
- `data.direction_split` — long/short stats + verdict
- `data.worst_trades` — list of 5 worst trades
- `data.simulations` — actual, stop_at_n, skip_or_stop_at_n, hard_stop_1, hard_stop_2
- `data.tags` — tag summary dict (may be null if no A6 data)
- `data.constants` — TRADE_LIMIT, OR_END_TIME, OVERSIZE_THRESHOLD, HARD_STOP_1, HARD_STOP_2

---

### 3. Generate Claude Observations

Using all computed data from step 2, generate 2-3 sentences of observations.
**Lines must be ≤ 60 characters.**

Tone depends on `data.result`:

**Red day (`data.net_pnl < -200`):**
- Sentence 1: The single moment the day was decided — cite specific time from timeline
  (e.g., "At 07:04 the session peaked at +$92; by 07:21 had crossed -$300.")
- Sentence 2: The primary behavioral violation — cite direction split, hourly breakdown,
  or tag data if available. Be specific: which hour had the most damage, which side.
- Sentence 3: One concrete rule to enforce tomorrow (cite constants: TRADE_LIMIT,
  HARD_STOP_1, or quality filter if tags show low_quality dominance).

**Green day (`data.net_pnl > +200`):**
- Sentence 1: What specifically produced the gain — which hour, which direction,
  how many trades. Cite actual numbers.
- Sentence 2: What behavior is repeatable (e.g., honored the trade limit, stayed
  disciplined on direction, stopped when ahead).
- Sentence 3: One specific behavior to carry into tomorrow.

**Flat day (`-200 <= data.net_pnl <= +200`):**
- 2 sentences: what the data shows, one observation worth noting.

If `data.tags` is non-null and has A6 data:
- **Red day:** reference `data.tags.decision_quality` percentages in sentence 2
  (e.g., "73% of trades were low_quality")
- **Green day:** reference high_quality trade performance if available

Store as `OBSERVATIONS_TEXT`.

---

### 4. Format full report

Build the complete report text using `data` + `OBSERVATIONS_TEXT`.
Use exact section headers and format shown below.
All P&L values: `+$X.XX` or `-$X.XX`.
All times: `HH:MM` (no timezone suffix).
Lines ≤ 60 characters (Telegram-ready).

```
=== Session Forensic: TARGET_DATE ===
Net P&L: +/-$X.XX  (N trades)
Result: [Green / Red / Flat]

── Intraday Timeline ───────────────────────
  HH:MM  Session open
  HH:MM  Peak: +$X.XX
  HH:MM  Drawdown begins        [omit if no drawdown]
  HH:MM  Crossed $300           [omit if never crossed]
  HH:MM  Session low: -$X.XX   [omit if same as close]
  HH:MM  Close: -$X.XX

── Hourly Breakdown ────────────────────────
  HH:00-HH:00  N trades  +/-$X.XX  W:N  L:N  oversized:N
  [one row per hour in data.hourly_breakdown]

── Direction Split ─────────────────────────
  LONG:   N trades  +/-$X.XX   win: N/N
  SHORT:  N trades  +/-$X.XX   win: N/N
  Verdict: [data.direction_split.verdict]

── Worst 5 Trades ──────────────────────────
  HH:MM  SIDE  NNNsh[*]  -$X.XX
  [* = oversized annotation; add footnote if any]
  (* = FIFO-aggregated position, not single order)

── Rule Simulations ────────────────────────
  Actual result:              -$X.XX
  Stop at N trades (any):     -$X.XX  (+$X saved)
  Skip OR, stop at N after 7AM: -$X.XX (+$X saved)
  Hard stop at -$300:         -$X.XX  (+$X saved)
  Hard stop at -$500:         -$X.XX  (+$X saved)
  Quality filter (dq=high + sq>=4): N trades  $X.XX  (delta: +/-$X.XX)
  [Omit quality filter row if data.tags is null]
  [If rule not triggered, show: "Rule not triggered — session ended before limit."]

── Tag Summary ─────────────────────────────   [omit section if data.tags is null]
  Decision Quality:
    high_quality:   N trades  (X%)
    medium_quality: N trades  (X%)
    low_quality:    N trades  (X%)

  Location — losing trades:      [omit if mid_range < 30% of losses]
    mid_range:      N  (X% of losses)
    [other location tags]

  Setup Quality — per-criterion breakdown:
  Criterion              Pass  Fail
  ─────────────────────────────────────────
  Location (not mid)      N     N
  Structure (clear)       N     N
  Acceptance/Rejection    N     N
  Range Potential >=0.5%  N     N  (n=N with VWAP)
  Volatility (not bal)    N     N
  VWAP Alignment          N     N

  Winners avg score: X.X  |  Losers avg score: X.X

  Rule Violations:           [omit if 0 violations]
    trade_allowed=N: N trades  P&L=$X.XX

── Observations ────────────────────────────
  [OBSERVATIONS_TEXT — 2-3 sentences, wrapped at 60 chars]
```

Store the complete formatted text as `REPORT_TEXT`.

---

### 5. Save artifact and print

**Ensure output directory exists:**
```bash
mkdir -p artifacts/session_forensic
```

**Save:**
```
artifacts/session_forensic/TARGET_DATE.md
```

Write `REPORT_TEXT` verbatim to the file.

**Print `REPORT_TEXT` to screen.**

**Print confirmation:**
```
Saved: artifacts/session_forensic/TARGET_DATE.md
```
