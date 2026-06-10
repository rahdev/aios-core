#!/usr/bin/env python3
"""
Run the daily trading job.

Usage:
    python scripts/run_trading_daily.py
    python scripts/run_trading_daily.py --symbol TSLA --price 250.0

This is AI advisory only - no trading execution.
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))


def _log(msg: str, error: bool = False) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[run_trading_daily] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)

from adapters.trading.daily_job import run_daily_job, create_sample_market_snapshot
from core_os.utils.time import utc_now_iso


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run daily trading job (AI advisory only)"
    )
    parser.add_argument("--symbol", default="TEST", help="Trading symbol")
    parser.add_argument("--price", type=float, default=100.0, help="Current price")
    parser.add_argument("--volume", type=int, default=1000, help="Trading volume")
    parser.add_argument("--date", help="Run date (YYYY-MM-DD), defaults to today")
    parser.add_argument("--json", action="store_true", help="Output as JSON")

    args = parser.parse_args()

    # Create market snapshot from args
    snapshot = {
        "timestamp": utc_now_iso(),
        "symbol": args.symbol.upper(),
        "price": args.price,
        "volume": args.volume,
        "metadata": {"source": "cli"},
    }

    # Run the job
    result = run_daily_job(market_snapshot=snapshot, run_date=args.date)

    if args.json:
        output = {
            "success": result.success,
            "decision": result.decision,
            "error": result.error,
            "input_hash": result.input_hash,
            "duration_seconds": result.duration_seconds,
            "steps_executed": result.steps_executed,
            "aborted": result.aborted,
            "abort_reason": result.abort_reason,
        }
        print(json.dumps(output, indent=2))
    else:
        _log("Trading Daily Job Result")
        _log(f"{'='*40}")
        _log(f"Success: {result.success}")
        _log(f"Input Hash: {result.input_hash[:12]}...")
        _log(f"Duration: {result.duration_seconds:.3f}s")
        _log(f"Steps: {' -> '.join(result.steps_executed)}")

        if result.aborted:
            _log(f"ABORTED: {result.abort_reason}")
        elif result.decision:
            _log(f"Decision: {result.decision['decision']}")
            _log(f"Confidence: {result.decision['confidence']}")
            _log(f"Reasoning: {result.decision['reasoning']}")

        if result.error:
            _log(f"Error: {result.error}", error=True)

        _log("[AI Advisory Only - No Trading Execution]")

    return 0 if result.success else 1


if __name__ == "__main__":
    sys.exit(main())
