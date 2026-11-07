"""A small keyed collection used by every reference-data table.

Sites, meters, tariffs and calendars are all "a set of records with a unique
identifier and a preferred iteration order".  :class:`Registry` is that,
with a :meth:`Registry.require` that raises an error naming the missing key
instead of a bare ``KeyError``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from typing import Any, Generic, TypeVar

from shunt.errors import DataError

__all__ = ["Registry"]

T = TypeVar("T")
K = TypeVar("K")


class Registry(Generic[K, T]):
    """An insertion-ordered mapping that can be frozen."""

    __slots__ = ("_items", "_label", "_frozen")

    def __init__(self, label: str = "record", items: Mapping[K, T] | None = None) -> None:
        self._label = label
        self._items: dict[K, T] = dict(items or {})
        self._frozen = False

    @classmethod
    def from_iterable(
        cls,
        label: str,
        items: Iterable[T],
        key: Callable[[T], K],
    ) -> Registry[K, T]:
        registry: Registry[K, T] = cls(label)
        for item in items:
            registry.add(key(item), item)
        return registry

    def add(self, key: K, value: T, replace: bool = False) -> T:
        if self._frozen:
            raise DataError(f"{self._label} registry is frozen", key=str(key))
        if not replace and key in self._items:
            raise DataError(f"duplicate {self._label}", key=str(key))
        self._items[key] = value
        return value

    def get(self, key: K, default: T | None = None) -> T | None:
        return self._items.get(key, default)

    def require(self, key: K) -> T:
        try:
            return self._items[key]
        except KeyError:
            raise DataError(f"unknown {self._label}", key=str(key)) from None

    def remove(self, key: K) -> T:
        if self._frozen:
            raise DataError(f"{self._label} registry is frozen", key=str(key))
        try:
            return self._items.pop(key)
        except KeyError:
            raise DataError(f"unknown {self._label}", key=str(key)) from None

    def freeze(self) -> Registry[K, T]:
        self._frozen = True
        return self

    @property
    def frozen(self) -> bool:
        return self._frozen

    @property
    def label(self) -> str:
        return self._label

    def keys(self) -> tuple[K, ...]:
        return tuple(self._items)

    def values(self) -> tuple[T, ...]:
        return tuple(self._items.values())

    def items(self) -> tuple[tuple[K, T], ...]:
        return tuple(self._items.items())

    def sorted_values(self, key: Callable[[T], Any] | None = None) -> list[T]:
        return sorted(self._items.values(), key=key) if key else list(self._items.values())

    def filter(self, predicate: Callable[[T], bool]) -> list[T]:
        return [value for value in self._items.values() if predicate(value)]

    def group_by(self, key: Callable[[T], K]) -> dict[K, list[T]]:
        grouped: dict[K, list[T]] = {}
        for value in self._items.values():
            grouped.setdefault(key(value), []).append(value)
        return grouped

    def __contains__(self, key: object) -> bool:
        return key in self._items

    def __getitem__(self, key: K) -> T:
        return self.require(key)

    def __iter__(self) -> Iterator[T]:
        return iter(self._items.values())

    def __len__(self) -> int:
        return len(self._items)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Registry({self._label!r}, {len(self._items)} entries)"
