"""
Multi-step pipeline runner.

Runs a sequence of named steps; stops on first failure (fail-closed).
Each step receives the accumulated context from prior steps.

Usage:
    from aios.workflows.pipeline import Pipeline, Step

    def ingest(ctx):
        return {"rows": load_data()}

    def validate(ctx):
        if ctx["rows"] < 1:
            raise ValueError("no rows")
        return {"valid": True}

    pipeline = Pipeline("my_domain", [
        Step("ingest", ingest),
        Step("validate", validate),
    ])
    result = pipeline.run({})
"""

from dataclasses import dataclass
from typing import Any, Callable

from aios.logging.audit import AuditLogger
from aios.utils.dates import utc_now, duration_seconds
from aios.workflows.result import StepResult, WorkflowResult


@dataclass
class Step:
    name: str
    fn: Callable[[dict[str, Any]], dict[str, Any] | None]
    skip_on_prior_failure: bool = True


class Pipeline:
    """Sequential step pipeline with per-step audit logging."""

    def __init__(
        self,
        domain: str,
        steps: list[Step],
        run_date: str | None = None,
        fail_fast: bool = True,
    ):
        self.domain = domain
        self.steps = steps
        self.run_date = run_date
        self.fail_fast = fail_fast

    def run(self, initial_context: dict[str, Any]) -> WorkflowResult:
        logger = AuditLogger(domain=self.domain, run_date=self.run_date)
        start = utc_now()
        ctx = dict(initial_context)
        step_results: list[StepResult] = []
        executed: list[str] = []
        last_error: str | None = None

        logger.log("pipeline_start", {"steps": [s.name for s in self.steps]})

        for step in self.steps:
            step_start = utc_now()
            logger.log("step_start", {"step": step.name})
            try:
                output = step.fn(ctx) or {}
                ctx.update(output)
                dur = duration_seconds(step_start)
                step_results.append(StepResult(step.name, True, output, duration_seconds=dur))
                executed.append(step.name)
                logger.log("step_complete", {"step": step.name, "duration_seconds": dur})
            except Exception as exc:
                dur = duration_seconds(step_start)
                last_error = f"{step.name}: {exc}"
                step_results.append(StepResult(step.name, False, error=str(exc), duration_seconds=dur))
                executed.append(step.name)
                logger.log("step_failed", {"step": step.name, "error": str(exc)})
                if self.fail_fast:
                    break

        success = last_error is None
        total_dur = duration_seconds(start)
        logger.log("pipeline_complete", {"success": success, "duration_seconds": total_dur})

        return WorkflowResult(
            success=success,
            decision=ctx if success else None,
            error=last_error,
            duration_seconds=total_dur,
            steps_executed=executed,
        )
