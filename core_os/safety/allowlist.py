"""Allowlist for permitted operations (Day 1: minimal/no-op)."""

from typing import Any


# Day 1: No shell commands allowed
ALLOWED_COMMANDS: set[str] = set()

# Day 1: Allowed symbols (empty = all blocked for safety)
ALLOWED_SYMBOLS: set[str] = set()


def is_command_allowed(command: str) -> bool:
    """
    Check if a shell command is in the allowlist.

    Day 1: Always returns False (no commands allowed).
    """
    return command in ALLOWED_COMMANDS


def is_symbol_allowed(symbol: str) -> bool:
    """
    Check if a trading symbol is in the allowlist.

    Day 1: Returns False if allowlist is empty (fail-closed).
    """
    if not ALLOWED_SYMBOLS:
        return False
    return symbol in ALLOWED_SYMBOLS


def add_allowed_symbol(symbol: str) -> None:
    """Add a symbol to the allowlist."""
    ALLOWED_SYMBOLS.add(symbol.upper())


def add_allowed_symbols(symbols: list[str]) -> None:
    """Add multiple symbols to the allowlist."""
    for symbol in symbols:
        add_allowed_symbol(symbol)


def clear_allowlists() -> None:
    """Clear all allowlists (for testing)."""
    ALLOWED_COMMANDS.clear()
    ALLOWED_SYMBOLS.clear()


def get_allowed_symbols() -> set[str]:
    """Return copy of allowed symbols."""
    return ALLOWED_SYMBOLS.copy()
