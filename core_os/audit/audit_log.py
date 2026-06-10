"""Append-only audit logging."""

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ARTIFACTS_BASE = Path("./artifacts")


class AuditLogger:
    """Append-only audit logger for trading jobs."""

    def __init__(self, domain: str = "trading", run_date: str | None = None):
        """
        Initialize audit logger.

        Args:
            domain: Domain name (e.g., "trading")
            run_date: Date string YYYY-MM-DD. Defaults to today.
        """
        self.domain = domain
        self.run_date = run_date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        self.log_dir = ARTIFACTS_BASE / domain / self.run_date
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.log_file = self.log_dir / "audit.jsonl"
        self.entries: list[dict[str, Any]] = []

    def log(
        self,
        event: str,
        data: dict[str, Any] | None = None,
        **kwargs: Any
    ) -> dict[str, Any]:
        """
        Append an audit entry.

        Args:
            event: Event type (e.g., "job_start", "validation_pass")
            data: Event data (will be sanitized)
            **kwargs: Additional fields

        Returns:
            The logged entry
        """
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event": event,
            "data": self._sanitize(data) if data else {},
            **kwargs
        }
        self.entries.append(entry)
        self._append_to_file(entry)
        return entry

    def _sanitize(self, data: dict[str, Any]) -> dict[str, Any]:
        """Remove sensitive fields from data before logging."""
        sensitive_keys = {"password", "secret", "token", "api_key", "apikey", "credential"}
        sanitized = {}
        for key, value in data.items():
            lower_key = key.lower()
            if any(s in lower_key for s in sensitive_keys):
                sanitized[key] = "[REDACTED]"
            elif isinstance(value, dict):
                sanitized[key] = self._sanitize(value)
            else:
                sanitized[key] = value
        return sanitized

    def _append_to_file(self, entry: dict[str, Any]) -> None:
        """Append entry to log file (append-only)."""
        with open(self.log_file, "a") as f:
            f.write(json.dumps(entry, default=str) + "\n")

    def save_input(self, input_data: dict[str, Any], input_hash: str) -> Path:
        """
        Save input data for replay capability.

        Args:
            input_data: The input data to save
            input_hash: Hash of the input data

        Returns:
            Path to saved input file
        """
        input_file = self.log_dir / f"input_{input_hash[:12]}.json"
        with open(input_file, "w") as f:
            json.dump(input_data, f, indent=2, default=str)
        return input_file

    def save_output(self, output_data: dict[str, Any], input_hash: str) -> Path:
        """
        Save output data for replay verification.

        Args:
            output_data: The output data to save
            input_hash: Hash of the corresponding input

        Returns:
            Path to saved output file
        """
        output_file = self.log_dir / f"output_{input_hash[:12]}.json"
        with open(output_file, "w") as f:
            json.dump(output_data, f, indent=2, default=str)
        return output_file

    def get_log_path(self) -> Path:
        """Return path to audit log file."""
        return self.log_file

    def get_log_dir(self) -> Path:
        """Return path to log directory."""
        return self.log_dir


def read_audit_log(log_path: Path) -> list[dict[str, Any]]:
    """Read all entries from an audit log file."""
    entries = []
    if log_path.exists():
        with open(log_path, "r") as f:
            for line in f:
                line = line.strip()
                if line:
                    entries.append(json.loads(line))
    return entries
