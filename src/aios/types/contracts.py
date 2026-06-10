"""
Core contracts and protocols for aios-core.

These define the interfaces that any domain must satisfy.
"""

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class ArtifactWriter(Protocol):
    """Any object that can persist a named artifact."""

    def write(self, name: str, data: Any) -> None: ...


@runtime_checkable
class Validator(Protocol):
    """Any object that can validate a dict."""

    def validate(self, data: dict[str, Any]) -> tuple[bool, str | None]: ...


@runtime_checkable
class AuditSink(Protocol):
    """Any object that can receive audit events."""

    def log(self, event: str, data: dict[str, Any] | None = None) -> dict[str, Any]: ...


# Standard decision constants
DECISION_ALLOW = "ALLOW"
DECISION_BLOCK = "BLOCK"

# Standard gate result type
GateDecision = dict[str, Any]
"""
A gate decision is a dict with at least:
  { "decision": "ALLOW" | "BLOCK", "confidence": float,
    "reasoning": str, "timestamp": str }
"""
