"""Time and date utilities for consistent timestamp handling across domains."""

from datetime import datetime, timezone


def utc_now() -> datetime:
    """Return current UTC datetime (timezone-aware)."""
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    """Return current UTC datetime as ISO 8601 string."""
    return utc_now().isoformat()


def today_str() -> str:
    """Return today's date as YYYY-MM-DD (UTC)."""
    return utc_now().strftime("%Y-%m-%d")


def parse_iso(iso_string: str) -> datetime:
    """Parse ISO 8601 string to timezone-aware datetime."""
    return datetime.fromisoformat(iso_string.replace("Z", "+00:00"))


def duration_seconds(start: datetime, end: datetime | None = None) -> float:
    """Seconds elapsed between start and end (defaults to now)."""
    end = end or utc_now()
    return (end - start).total_seconds()
