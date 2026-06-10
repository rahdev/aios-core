"""Append-only audit logging for any domain."""

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class AuditLogger:
    """
    Append-only audit logger.

    Domain-agnostic: pass any domain name (e.g. "trading", "va_claim", "cre").
    Each run gets its own timestamped directory under artifacts/<domain>/<run_date>/.
    """

    def __init__(self, domain: str, run_date: str | None = None, base_path: Path | None = None):
        self.domain = domain
        self.run_date = run_date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        base = base_path or Path("./artifacts")
        self.log_dir = base / domain / self.run_date
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.log_file = self.log_dir / "audit.jsonl"
        self.entries: list[dict[str, Any]] = []

    def log(self, event: str, data: dict[str, Any] | None = None, **kwargs: Any) -> dict[str, Any]:
        """Append an audit entry; returns the written entry."""
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "domain": self.domain,
            "event": event,
            "data": self._sanitize(data) if data else {},
            **kwargs,
        }
        self.entries.append(entry)
        with open(self.log_file, "a") as f:
            f.write(json.dumps(entry, default=str) + "\n")
        return entry

    def save_input(self, input_data: dict[str, Any], input_hash: str) -> Path:
        """Persist raw input for deterministic replay."""
        path = self.log_dir / f"input_{input_hash[:12]}.json"
        with open(path, "w") as f:
            json.dump(input_data, f, indent=2, default=str)
        return path

    def save_output(self, output_data: dict[str, Any], input_hash: str) -> Path:
        """Persist output keyed to its input hash."""
        path = self.log_dir / f"output_{input_hash[:12]}.json"
        with open(path, "w") as f:
            json.dump(output_data, f, indent=2, default=str)
        return path

    def get_log_path(self) -> Path:
        return self.log_file

    def get_log_dir(self) -> Path:
        return self.log_dir

    # ------------------------------------------------------------------
    _SENSITIVE = {"password", "secret", "token", "api_key", "apikey", "credential", "auth"}

    def _sanitize(self, data: dict[str, Any]) -> dict[str, Any]:
        out = {}
        for key, value in data.items():
            if any(s in key.lower() for s in self._SENSITIVE):
                out[key] = "[REDACTED]"
            elif isinstance(value, dict):
                out[key] = self._sanitize(value)
            else:
                out[key] = value
        return out


def read_audit_log(log_path: Path) -> list[dict[str, Any]]:
    """Read all entries from a .jsonl audit log file."""
    if not log_path.exists():
        return []
    entries = []
    with open(log_path, "r") as f:
        for line in f:
            line = line.strip()
            if line:
                entries.append(json.loads(line))
    return entries
