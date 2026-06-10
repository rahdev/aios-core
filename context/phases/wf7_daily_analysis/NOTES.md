Phase Spec: WF7 — /daily_analysis Command + Trading Intelligence Storage

Create a new /daily_analysis command that generates a structured daily trading summary and saves it as both JSON and Markdown artifacts. Standalone command — not wired to /daily_update.

Files to create:

.claude/commands/daily_analysis.md — new command (sole deliverable)
artifacts/trading_analysis/ — output directory (already gitignored via artifacts/)
/daily_analysis command behavior:

Optional flag: --date YYYY-MM-DD — defaults to today's date if omitted.

Step 1 — Load trades
Read data/output/journal.xlsx using Python/pandas. Filter for the target date. If no trades found, print No trades found for [date]. and stop.

Step 2 — Compute metrics

Compute all of the following. All times in PST (market open = 6:30 AM PST = 9:30 AM EST):

Net P&L, total trade count, session length (first → last trade time)
Day high cumulative P&L + time, day low cumulative P&L + time
Whether the day went positive at any point
Max drawdown: largest peak-to-trough decline in cumulative P&L — dollar amount, start time, end time, root cause (worst single trade in the sequence)
Max run-up: largest trough-to-peak increase in cumulative P&L — dollar amount, start time, end time
Long vs Short breakdown: trade count, total P&L, winners, losers, win rate, avg P&L per trade
Oversized positions (200+ shares): list each with time, side, qty, entry price, exit price, P&L
Opening range (6:30–7:00 PST): trade count, whether drawdown was concentrated there, whether an ORB setup appeared around 7:00 PST
Qualitative observations: directional bias vs tape, chasing vs pullback entries on losers, discipline notes (size control, revenge trading after losses, stopping point quality), one-line verdict (what was done well + single most important thing to improve)
Step 3 — Print summary to screen

Print the full formatted summary with clear section headers matching the metrics above.

Step 4 — Save artifacts

Save two files to artifacts/trading_analysis/:

YYYY-MM-DD.json — all computed metrics as machine-readable JSON. Schema:


{
  "date": "YYYY-MM-DD",
  "net_pnl": 0.00,
  "trade_count": 0,
  "session_start": "HH:MM PST",
  "session_end": "HH:MM PST",
  "day_high_pnl": 0.00,
  "day_high_time": "HH:MM PST",
  "day_low_pnl": 0.00,
  "day_low_time": "HH:MM PST",
  "went_positive": true,
  "max_drawdown": {
    "amount": 0.00,
    "start_time": "HH:MM PST",
    "end_time": "HH:MM PST",
    "root_cause": ""
  },
  "max_runup": {
    "amount": 0.00,
    "start_time": "HH:MM PST",
    "end_time": "HH:MM PST"
  },
  "long": {
    "count": 0, "total_pnl": 0.00, "winners": 0, "losers": 0,
    "win_rate": 0.00, "avg_pnl": 0.00
  },
  "short": {
    "count": 0, "total_pnl": 0.00, "winners": 0, "losers": 0,
    "win_rate": 0.00, "avg_pnl": 0.00
  },
  "oversized_positions": [],
  "opening_range": {
    "trade_count": 0,
    "drawdown_concentrated": false,
    "orb_setup_appeared": false
  },
  "observations": {
    "directional_bias_correct": true,
    "chasing_detected": false,
    "discipline_notes": "",
    "verdict": ""
  }
}
YYYY-MM-DD.md — the same human-readable summary printed to screen, saved verbatim.

Confirm both files saved with their paths at the end of output.

This is a WF-track change — .claude/commands/ only. No changes to domain/, adapters/, core_os/, or schemas/. Tests, schema updates, and replay verification do not apply.

Future commands this enables (out of scope for this phase):

/weekly_review — reads last 5–7 JSON files, surfaces trends
/performance_trends — queries all JSON files for pattern analysis (drawdown by session length, win rate by side over time, etc.)
