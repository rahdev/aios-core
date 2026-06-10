"""Generic job runner with safety checks and audit logging."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

from core_os.audit.audit_log import AuditLogger
from core_os.safety.kill_switch import is_kill_switch_active
from core_os.schemas.validate import validate
from core_os.utils.hashing import hash_dict
from core_os.utils.time import utc_now, duration_seconds


@dataclass
class JobResult:
    """Result of a job execution."""
    success: bool
    decision: dict[str, Any] | None = None
    error: str | None = None
    input_hash: str = ""
    duration_seconds: float = 0.0
    steps_executed: list[str] = field(default_factory=list)
    aborted: bool = False
    abort_reason: str = ""


class JobRunner:
    """
    Generic job runner with built-in safety and audit.

    Implements fail-closed behavior: any failure results in BLOCK.
    """

    def __init__(
        self,
        domain: str,
        input_schema: str,
        output_schema: str,
        kill_switch_path: str | None = None,
    ):
        """
        Initialize job runner.

        Args:
            domain: Domain name for audit logs
            input_schema: Name of input JSON schema (without .schema.json)
            output_schema: Name of output JSON schema
            kill_switch_path: Optional custom kill switch path
        """
        self.domain = domain
        self.input_schema = input_schema
        self.output_schema = output_schema
        self.kill_switch_path = kill_switch_path
        self.logger: AuditLogger | None = None

    def run(
        self,
        input_data: dict[str, Any],
        ai_function: Callable[[dict[str, Any]], dict[str, Any]],
        run_date: str | None = None,
    ) -> JobResult:
        """
        Execute a job with full safety checks and audit logging.

        Args:
            input_data: Input data to process
            ai_function: Function that takes input and returns decision
            run_date: Optional date for audit logs (YYYY-MM-DD)

        Returns:
            JobResult with decision or error
        """
        start_time = utc_now()
        steps: list[str] = []
        self.logger = AuditLogger(domain=self.domain, run_date=run_date)

        input_hash = hash_dict(input_data)

        self.logger.log("job_start", {"input_hash": input_hash})
        steps.append("job_start")

        # Step 1: Check kill switch
        if is_kill_switch_active():
            self.logger.log("kill_switch_active", {"action": "abort"})
            steps.append("kill_switch_check")
            return JobResult(
                success=False,
                aborted=True,
                abort_reason="Kill switch active",
                input_hash=input_hash,
                duration_seconds=duration_seconds(start_time),
                steps_executed=steps,
            )
        steps.append("kill_switch_check")
        self.logger.log("kill_switch_check", {"active": False})

        # Step 2: Validate input
        valid, error = validate(input_data, self.input_schema)
        if not valid:
            self.logger.log("input_validation_failed", {"error": error})
            steps.append("input_validation")
            return self._fail_closed(
                input_hash, start_time, steps,
                f"Input validation failed: {error}"
            )
        steps.append("input_validation")
        self.logger.log("input_validation_passed", {"schema": self.input_schema})

        # Save input for replay
        self.logger.save_input(input_data, input_hash)
        steps.append("input_saved")

        # Step 3: Call AI function
        try:
            decision = ai_function(input_data)
            steps.append("ai_function_called")
            self.logger.log("ai_function_returned", {"has_decision": decision is not None})
        except Exception as e:
            self.logger.log("ai_function_error", {"error": str(e)})
            steps.append("ai_function_error")
            return self._fail_closed(
                input_hash, start_time, steps,
                f"AI function error: {e}"
            )

        # Step 4: Validate decision (fail-closed)
        if decision is None:
            self.logger.log("decision_missing", {"action": "fail_closed"})
            return self._fail_closed(
                input_hash, start_time, steps,
                "AI returned no decision"
            )

        valid, error = validate(decision, self.output_schema)
        if not valid:
            self.logger.log("decision_validation_failed", {
                "error": error,
                "action": "fail_closed"
            })
            steps.append("decision_validation")
            return self._fail_closed(
                input_hash, start_time, steps,
                f"Decision validation failed: {error}"
            )
        steps.append("decision_validation")
        self.logger.log("decision_validation_passed", {"decision": decision["decision"]})

        # Save output for replay verification
        self.logger.save_output(decision, input_hash)
        steps.append("output_saved")

        duration = duration_seconds(start_time)
        self.logger.log("job_complete", {
            "success": True,
            "decision": decision["decision"],
            "duration_seconds": duration,
            "steps_executed": steps,
        })

        return JobResult(
            success=True,
            decision=decision,
            input_hash=input_hash,
            duration_seconds=duration,
            steps_executed=steps,
        )

    def _fail_closed(
        self,
        input_hash: str,
        start_time: datetime,
        steps: list[str],
        error: str,
    ) -> JobResult:
        """Create a fail-closed BLOCK result."""
        from core_os.utils.time import utc_now_iso

        block_decision = {
            "decision": "BLOCK",
            "confidence": 1.0,
            "reasoning": f"Fail-closed: {error}",
            "timestamp": utc_now_iso(),
        }

        duration = duration_seconds(start_time)

        if self.logger:
            self.logger.save_output(block_decision, input_hash)
            self.logger.log("fail_closed", {
                "error": error,
                "decision": "BLOCK",
                "duration_seconds": duration,
            })

        return JobResult(
            success=False,
            decision=block_decision,
            error=error,
            input_hash=input_hash,
            duration_seconds=duration,
            steps_executed=steps,
        )
