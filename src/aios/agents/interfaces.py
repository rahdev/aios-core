"""
Agent interfaces — domain-agnostic contracts for LLM/AI callers.

A domain provides a concrete implementation that wraps its LLM of choice
(Anthropic, Ollama, OpenAI, etc.).
"""

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class AIAgent(Protocol):
    """Minimal contract any AI agent must satisfy."""

    def call(
        self,
        prompt: str,
        context: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> str:
        """Send prompt + optional context; return response text."""
        ...


@runtime_checkable
class StructuredAgent(Protocol):
    """Agent that returns structured (dict) output."""

    def call(
        self,
        prompt: str,
        context: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Send prompt; return parsed dict response."""
        ...
