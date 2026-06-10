#!/usr/bin/env python3
"""
Replay a trading job from saved input and verify deterministic output.

Usage:
    python scripts/replay_trading_daily.py --date 2024-01-15
    python scripts/replay_trading_daily.py --input-file artifacts/trading/2024-01-15/input_abc123.json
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
    line = f"[replay_trading_daily] {ts} {msg}"
    if error:
        print(line, file=sys.stderr, flush=True)
    else:
        print(line, flush=True)

from adapters.trading.daily_job import run_daily_job, stub_ai_decision
from core_os.utils.hashing import hash_dict, verify_hash


ARTIFACTS_BASE = Path("./artifacts/trading")


def find_latest_input(date: str) -> Path | None:
    """Find the most recent input file for a given date."""
    date_dir = ARTIFACTS_BASE / date
    if not date_dir.exists():
        return None

    input_files = list(date_dir.glob("input_*.json"))
    if not input_files:
        return None

    # Return most recently modified
    return max(input_files, key=lambda p: p.stat().st_mtime)


def find_corresponding_output(input_file: Path) -> Path | None:
    """Find the output file corresponding to an input file."""
    # input_abc123.json -> output_abc123.json
    hash_part = input_file.stem.replace("input_", "")
    output_file = input_file.parent / f"output_{hash_part}.json"
    return output_file if output_file.exists() else None


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Replay trading job and verify deterministic output"
    )
    parser.add_argument("--date", help="Date to replay (YYYY-MM-DD)")
    parser.add_argument("--input-file", help="Specific input file to replay")
    parser.add_argument("--verify-only", action="store_true",
                        help="Only verify without re-running")

    args = parser.parse_args()

    # Find input file
    if args.input_file:
        input_path = Path(args.input_file)
    elif args.date:
        input_path = find_latest_input(args.date)
        if not input_path:
            _log(f"No input files found for date: {args.date}", error=True)
            return 1
    else:
        _log("Must specify --date or --input-file", error=True)
        return 1

    if not input_path.exists():
        _log(f"Input file not found: {input_path}", error=True)
        return 1

    # Load input
    with open(input_path) as f:
        input_data = json.load(f)

    input_hash = hash_dict(input_data)
    _log(f"Replay Trading Daily Job")
    _log(f"{'='*40}")
    _log(f"Input file: {input_path}")
    _log(f"Input hash: {input_hash[:12]}...")

    # Find original output for comparison
    original_output_path = find_corresponding_output(input_path)
    original_output = None
    if original_output_path:
        with open(original_output_path) as f:
            original_output = json.load(f)
        _log(f"Original output: {original_output_path}")

    if args.verify_only:
        if not original_output:
            _log("No original output to verify", error=True)
            return 1
        _log(f"Original Decision: {original_output['decision']}")
        _log(f"Confidence: {original_output['confidence']}")
        _log("[Verify-only mode - no replay executed]")
        return 0

    # Re-run the job with same input
    _log("Re-running job...")

    # Extract date from input path for audit logs
    run_date = input_path.parent.name

    result = run_daily_job(
        market_snapshot=input_data,
        ai_function=stub_ai_decision,
        run_date=f"{run_date}_replay",  # Use separate replay directory
    )

    _log("Replay Result:")
    _log(f"Success: {result.success}")
    _log(f"New hash: {result.input_hash[:12]}...")

    if result.decision:
        _log(f"Decision: {result.decision['decision']}")
        _log(f"Confidence: {result.decision['confidence']}")

    # Verify determinism (compare decision, not timestamp)
    if original_output and result.decision:
        original_decision = original_output.get("decision")
        replay_decision = result.decision.get("decision")
        original_confidence = original_output.get("confidence")
        replay_confidence = result.decision.get("confidence")

        is_deterministic = (
            original_decision == replay_decision and
            original_confidence == replay_confidence
        )

        _log("Determinism Check:")
        _log(f"  Original decision: {original_decision}")
        _log(f"  Replay decision:   {replay_decision}")
        _log(f"  Match: {'YES' if is_deterministic else 'NO'}")

        if not is_deterministic:
            _log("WARNING: Non-deterministic output detected!", error=True)
            return 1

    _log("[AI Advisory Only - No Trading Execution]")
    return 0 if result.success else 1


if __name__ == "__main__":
    sys.exit(main())
