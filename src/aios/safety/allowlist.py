"""
Generic allowlist for controlling permitted entities.

Domains extend this for their own gating needs
(e.g. allowed symbols, allowed claim types, allowed property IDs).
"""

from typing import Generic, TypeVar

T = TypeVar("T")


class Allowlist(Generic[T]):
    """
    Generic fail-closed allowlist.

    Empty allowlist → everything blocked (fail-closed).
    Non-empty → only listed items pass.
    """

    def __init__(self) -> None:
        self._items: set[T] = set()

    def add(self, item: T) -> None:
        self._items.add(item)

    def add_many(self, items: list[T]) -> None:
        self._items.update(items)

    def remove(self, item: T) -> None:
        self._items.discard(item)

    def is_allowed(self, item: T) -> bool:
        """Return False if allowlist is empty (fail-closed)."""
        if not self._items:
            return False
        return item in self._items

    def clear(self) -> None:
        self._items.clear()

    def items(self) -> set[T]:
        return self._items.copy()

    def __len__(self) -> int:
        return len(self._items)
