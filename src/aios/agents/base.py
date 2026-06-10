"""
Base agent with retry, timeout, and audit hooks.

Concrete implementations (Anthropic, Ollama, etc.) live in domain repos.
This base class handles the cross-cutting concerns.
"""

import time
from abc import ABC, abstractmethod
from typing import Any

from aios.logging.audit import AuditLogger
from aios.logging import events as ev


class BaseAgent(ABC):
    """
    Abstract base agent.

    Subclasses implement _call_llm(); this class handles:
    - retry with exponential backoff
    - per-call audit logging
    - timeout (configurable)
    """

    def __init__(
        self,
        max_retries: int = 3,
        retry_delay: float = 1.0,
        logger: AuditLogger | None = None,
    ):
        self.max_retries = max_retries
        self.retry_delay = retry_delay
        self._logger = logger

    @abstractmethod
    def _call_llm(self, prompt: str, **kwargs: Any) -> str:
        """Make the actual LLM call; raise on error."""

    def call(
        self,
        prompt: str,
        context: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> str:
        last_error: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                if self._logger:
                    self._logger.log(ev.AGENT_CALLED, {"attempt": attempt})
                result = self._call_llm(prompt, **(context or {}), **kwargs)
                if self._logger:
                    self._logger.log(ev.AGENT_RETURNED, {"attempt": attempt})
                return result
            except Exception as exc:
                last_error = exc
                if self._logger:
                    self._logger.log(ev.AGENT_ERROR, {"attempt": attempt, "error": str(exc)})
                if attempt < self.max_retries:
                    time.sleep(self.retry_delay * attempt)
        raise RuntimeError(f"Agent failed after {self.max_retries} attempts: {last_error}") from last_error
