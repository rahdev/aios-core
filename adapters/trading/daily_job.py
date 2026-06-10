"""Daily trading job - AI advisory only, no execution."""

from typing import Any

from core_os.runner.job_runner import JobRunner, JobResult
from core_os.utils.time import utc_now_iso


def stub_ai_decision(input_data: dict[str, Any]) -> dict[str, Any]:
    """
    Stub AI function that returns a hardcoded GateDecision.

    Day 1: Returns BLOCK with low confidence.
    This is advisory only - no trading execution.

    Args:
        input_data: MarketSnapshot data

    Returns:
        GateDecision dict
    """
    symbol = input_data.get("symbol", "UNKNOWN")
    return {
        "decision": "BLOCK",
        "confidence": 0.5,
        "reasoning": f"Day 1 stub: No AI model loaded. Symbol: {symbol}. Advisory only.",
        "timestamp": utc_now_iso(),
    }


def create_sample_market_snapshot() -> dict[str, Any]:
    """Create a sample MarketSnapshot for testing."""
    return {
        "timestamp": utc_now_iso(),
        "symbol": "TEST",
        "price": 100.0,
        "volume": 1000,
        "metadata": {"source": "test"},
    }


def run_daily_job(
    market_snapshot: dict[str, Any] | None = None,
    ai_function: Any = None,
    run_date: str | None = None,
) -> JobResult:
    """
    Execute the daily trading job.

    This is AI advisory only - no trading execution occurs.

    Args:
        market_snapshot: MarketSnapshot data. Uses sample if None.
        ai_function: AI function to use. Uses stub if None.
        run_date: Date for audit logs (YYYY-MM-DD)

    Returns:
        JobResult with advisory decision
    """
    runner = JobRunner(
        domain="trading",
        input_schema="market_snapshot",
        output_schema="gate_decision",
    )

    input_data = market_snapshot or create_sample_market_snapshot()
    ai_func = ai_function or stub_ai_decision

    return runner.run(input_data, ai_func, run_date=run_date)
