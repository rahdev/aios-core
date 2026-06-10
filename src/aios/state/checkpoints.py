"""
Run checkpoints: save/restore workflow state for long-running or restartable jobs.

Persists a simple JSON checkpoint so an interrupted workflow can resume
from the last completed step rather than restarting from scratch.
"""

import json
from pathlib import Path
from typing import Any


class CheckpointStore:
    """
    File-backed checkpoint store for a single workflow run.

    Usage:
        store = CheckpointStore(Path("artifacts/checkpoints/run-2026-06-09.json"))
        store.mark_done("ingest")
        store.mark_done("validate", {"rows": 42})

        if store.is_done("ingest"):
            ...
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._state: dict[str, Any] = {}
        if path.exists():
            with open(path) as f:
                self._state = json.load(f)

    def mark_done(self, step: str, data: dict[str, Any] | None = None) -> None:
        self._state[step] = {"done": True, "data": data or {}}
        self._flush()

    def is_done(self, step: str) -> bool:
        return bool(self._state.get(step, {}).get("done"))

    def get_data(self, step: str) -> dict[str, Any]:
        return self._state.get(step, {}).get("data", {})

    def reset(self) -> None:
        self._state = {}
        self._flush()

    def _flush(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "w") as f:
            json.dump(self._state, f, indent=2, default=str)
