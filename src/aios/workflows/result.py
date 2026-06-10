"""Workflow result contracts."""

from dataclasses import dataclass, field
from typing import Any


@dataclass
class StepResult:
    """Result of a single workflow step."""
    step: str
    success: bool
    data: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    duration_seconds: float = 0.0


@dataclass
class WorkflowResult:
    """Result of a complete workflow run."""
    success: bool
    decision: dict[str, Any] | None = None
    error: str | None = None
    input_hash: str = ""
    duration_seconds: float = 0.0
    steps_executed: list[str] = field(default_factory=list)
    aborted: bool = False
    abort_reason: str = ""

    @property
    def is_blocked(self) -> bool:
        return (
            not self.success
            and self.decision is not None
            and self.decision.get("decision") == "BLOCK"
        )

    @property
    def is_allowed(self) -> bool:
        return (
            self.success
            and self.decision is not None
            and self.decision.get("decision") == "ALLOW"
        )
