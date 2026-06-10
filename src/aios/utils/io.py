"""I/O utilities: safe file reads/writes, directory helpers."""

import json
from pathlib import Path
from typing import Any


def ensure_dir(path: Path) -> Path:
    """Create directory and parents if needed; return path."""
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_json(path: Path, data: Any, indent: int = 2) -> Path:
    """Write data as JSON to path; creates parent dirs."""
    ensure_dir(path.parent)
    with open(path, "w") as f:
        json.dump(data, f, indent=indent, default=str)
    return path


def read_json(path: Path) -> Any:
    """Read and parse JSON from path."""
    with open(path, "r") as f:
        return json.load(f)


def append_jsonl(path: Path, record: dict[str, Any]) -> None:
    """Append a single JSON record as a newline to a .jsonl file."""
    ensure_dir(path.parent)
    with open(path, "a") as f:
        f.write(json.dumps(record, default=str) + "\n")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    """Read all records from a .jsonl file."""
    if not path.exists():
        return []
    records = []
    with open(path, "r") as f:
        for line in f:
            line = line.strip()
            if line:
                records.append(json.loads(line))
    return records


def read_text(path: Path, default: str = "") -> str:
    """Read text from path; return default if file not found."""
    if not path.exists():
        return default
    return path.read_text()
