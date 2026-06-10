"""
Generic AI workflow runner with built-in safety, validation, and audit.

Usage:
    from aios.workflows.runner import WorkflowRunner

    runner = WorkflowRunner(
        domain="trading",
        input_schema_path=Path("schemas/market_snapshot.schema.json"),
        output_schema_path=Path("schemas/gate_decision.schema.json"),
        kill_switch_path=Path("config/STOP_TRADING"),
    )
    result = runner.run(input_data, my_ai_function)
"""

from pathlib import Path
from typing import Any, Callable

from aios.logging.audit import AuditLogger
from aios.logging import events as ev
from aios.safety.kill_switch import is_kill_switch_active
from aios.utils.dates import utc_now, utc_now_iso, duration_seconds
from aios.utils.hashing import hash_dict
from aios.validation.engine import validate_against_file
from aios.workflows.result import WorkflowResult


class WorkflowRunner:
    """
    Domain-agnostic workflow executor.

    Implements fail-closed behavior: any failure → BLOCK + audit record.
    Provides deterministic replay via input/output artifact persistence.
    """

    def __init__(
        self,
        domain: str,
        input_schema_path: Path | None = None,
        output_schema_path: Path | None = None,
        kill_switch_path: Path | None = None,
        artifacts_base: Path | None = None,
    ):
        self.domain = domain
        self.input_schema_path = input_schema_path
        self.output_schema_path = output_schema_path
        self.kill_switch_path = kill_switch_path
        self.artifacts_base = artifacts_base
        self._logger: AuditLogger | None = None

    def run(
        self,
        input_data: dict[str, Any],
        ai_function: Callable[[dict[str, Any]], dict[str, Any] | None],
        run_date: str | None = None,
    ) -> WorkflowResult:
        """
        Execute a workflow step with full safety checks and audit logging.

        Args:
            input_data:   Raw input to validate and pass to ai_function.
            ai_function:  Callable that takes validated input, returns decision dict or None.
            run_date:     Optional date string (YYYY-MM-DD) for audit directory.

        Returns:
            WorkflowResult — always returned, never raises.
        """
        start = utc_now()
        steps: list[str] = []
        kwargs = {}
        if self.artifacts_base:
            kwargs["base_path"] = self.artifacts_base
        self._logger = AuditLogger(domain=self.domain, run_date=run_date, **kwargs)

        input_hash = hash_dict(input_data)
        self._logger.log(ev.JOB_START, {"input_hash": input_hash})
        steps.append(ev.JOB_START)

        # 1 — Kill switch
        if is_kill_switch_active(self.kill_switch_path):
            self._logger.log(ev.KILL_SWITCH_ACTIVE, {"action": "abort"})
            return WorkflowResult(
                success=False,
                aborted=True,
                abort_reason="Kill switch active",
                input_hash=input_hash,
                duration_seconds=duration_seconds(start),
                steps_executed=steps,
            )
        steps.append(ev.KILL_SWITCH_CLEAR)

        # 2 — Validate input
        if self.input_schema_path:
            valid, err = validate_against_file(input_data, self.input_schema_path)
            if not valid:
                self._logger.log(ev.INPUT_INVALID, {"error": err})
                return self._fail_closed(input_hash, start, steps, f"Input invalid: {err}")
            self._logger.log(ev.INPUT_VALID, {"schema": str(self.input_schema_path)})
        steps.append(ev.INPUT_VALID)

        # Persist input for replay
        self._logger.save_input(input_data, input_hash)
        steps.append(ev.INPUT_SAVED)

        # 3 — Call AI function
        try:
            decision = ai_function(input_data)
            steps.append(ev.AGENT_RETURNED)
            self._logger.log(ev.AGENT_RETURNED, {"has_decision": decision is not None})
        except Exception as exc:
            self._logger.log(ev.AGENT_ERROR, {"error": str(exc)})
            return self._fail_closed(input_hash, start, steps, f"Agent error: {exc}")

        if decision is None:
            return self._fail_closed(input_hash, start, steps, "Agent returned no decision")

        # 4 — Validate output
        if self.output_schema_path:
            valid, err = validate_against_file(decision, self.output_schema_path)
            if not valid:
                self._logger.log(ev.OUTPUT_INVALID, {"error": err})
                return self._fail_closed(input_hash, start, steps, f"Output invalid: {err}")
            self._logger.log(ev.OUTPUT_VALID, {"schema": str(self.output_schema_path)})
        steps.append(ev.OUTPUT_VALID)

        self._logger.save_output(decision, input_hash)
        steps.append(ev.OUTPUT_SAVED)

        dur = duration_seconds(start)
        self._logger.log(ev.JOB_COMPLETE, {
            "decision": decision.get("decision"),
            "duration_seconds": dur,
        })

        return WorkflowResult(
            success=True,
            decision=decision,
            input_hash=input_hash,
            duration_seconds=dur,
            steps_executed=steps,
        )

    def _fail_closed(
        self,
        input_hash: str,
        start: Any,
        steps: list[str],
        error: str,
    ) -> WorkflowResult:
        block = {
            "decision": "BLOCK",
            "confidence": 1.0,
            "reasoning": f"Fail-closed: {error}",
            "timestamp": utc_now_iso(),
        }
        dur = duration_seconds(start)
        if self._logger:
            self._logger.save_output(block, input_hash)
            self._logger.log(ev.FAIL_CLOSED, {"error": error, "duration_seconds": dur})
        return WorkflowResult(
            success=False,
            decision=block,
            error=error,
            input_hash=input_hash,
            duration_seconds=dur,
            steps_executed=steps,
        )
