"""Hashing utilities for input verification and replay."""

import hashlib
import json
from typing import Any


def hash_dict(data: dict[str, Any]) -> str:
    """
    Create deterministic hash of a dictionary.

    Uses canonical JSON serialization for determinism.

    Args:
        data: Dictionary to hash

    Returns:
        SHA-256 hex digest
    """
    # Sort keys for deterministic serialization
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def hash_string(data: str) -> str:
    """
    Create hash of a string.

    Args:
        data: String to hash

    Returns:
        SHA-256 hex digest
    """
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def verify_hash(data: dict[str, Any], expected_hash: str) -> bool:
    """
    Verify that data matches expected hash.

    Args:
        data: Dictionary to verify
        expected_hash: Expected SHA-256 hex digest

    Returns:
        True if hash matches, False otherwise
    """
    return hash_dict(data) == expected_hash
