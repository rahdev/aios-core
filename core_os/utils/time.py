"""Time utilities for consistent timestamp handling."""

from datetime import datetime, timezone


def utc_now() -> datetime:
    """Return current UTC datetime."""
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    """Return current UTC datetime as ISO 8601 string."""
    return utc_now().isoformat()


def today_str() -> str:
    """Return today's date as YYYY-MM-DD string."""
    return utc_now().strftime("%Y-%m-%d")


def parse_iso(iso_string: str) -> datetime:
    """Parse ISO 8601 string to datetime."""
    return datetime.fromisoformat(iso_string.replace("Z", "+00:00"))


def duration_seconds(start: datetime, end: datetime | None = None) -> float:
    """
    Calculate duration in seconds.

    Args:
        start: Start datetime
        end: End datetime. Defaults to now.

    Returns:
        Duration in seconds
    """
    end = end or utc_now()
    return (end - start).total_seconds()
