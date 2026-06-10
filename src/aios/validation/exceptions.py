"""Validation exceptions for fail-closed pipelines."""


class ValidationError(Exception):
    """Raised when schema validation fails and the caller should fail-closed."""

    def __init__(self, message: str, field: str | None = None):
        super().__init__(message)
        self.field = field


class MappingError(Exception):
    """Raised when an external response cannot be mapped to a domain model."""
