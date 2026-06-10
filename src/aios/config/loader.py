"""
Config loader: reads .env files and environment variables.

Works without python-dotenv — falls back to stdlib os.environ.
Installs python-dotenv for richer .env support via: pip install python-dotenv
"""

import os
from pathlib import Path
from typing import Any


def load_env(env_path: Path | None = None) -> None:
    """
    Load .env file into os.environ if python-dotenv is available.
    Silent no-op if file doesn't exist or dotenv not installed.
    """
    path = env_path or Path(".env")
    if not path.exists():
        return
    try:
        from dotenv import load_dotenv
        load_dotenv(path, override=False)
    except ImportError:
        _parse_env_file(path)


def _parse_env_file(path: Path) -> None:
    """Minimal .env parser (no dotenv dependency)."""
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value


def require_env(key: str) -> str:
    """Return env var value; raise if not set."""
    value = os.getenv(key)
    if not value:
        raise EnvironmentError(f"Required environment variable not set: {key}")
    return value


def optional_env(key: str, default: str = "") -> str:
    """Return env var value or default."""
    return os.getenv(key, default)


def get_config(keys: list[str], env_path: Path | None = None) -> dict[str, Any]:
    """Load .env and return a dict of the requested keys (None if missing)."""
    load_env(env_path)
    return {key: os.getenv(key) for key in keys}
