"""Hashing utilities for deterministic artifact identification and replay."""

import hashlib
import json
from typing import Any


def hash_dict(data: dict[str, Any]) -> str:
    """SHA-256 of a dictionary using canonical JSON serialization (sorted keys)."""
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def hash_string(data: str) -> str:
    """SHA-256 of a UTF-8 string."""
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def hash_bytes(data: bytes) -> str:
    """SHA-256 of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def verify_hash(data: dict[str, Any], expected_hash: str) -> bool:
    """Return True if data hashes to expected_hash."""
    return hash_dict(data) == expected_hash
