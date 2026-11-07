"""Identifiers.

Meter data arrives from several systems and the identifiers are the join.  The
engine normalises them once, at the edge, and then treats them as opaque: an
identifier is upper-cased, has its surrounding whitespace stripped and its
internal runs of whitespace collapsed to a single underscore.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from shunt.errors import DataError

__all__ = ["normalise_id", "Identifier", "ChannelKey", "is_valid_id"]

_ALLOWED = re.compile(r"^[A-Z0-9][A-Z0-9._:-]*$")
_WHITESPACE = re.compile(r"\s+")


def normalise_id(raw: str, kind: str = "identifier") -> str:
    """Normalise and validate an identifier read from a file."""

    if raw is None:
        raise DataError(f"missing {kind}")
    text = _WHITESPACE.sub("_", str(raw).strip()).upper()
    if not text:
        raise DataError(f"empty {kind}")
    if len(text) > 64:
        raise DataError(f"{kind} is too long", value=text[:32] + "...", length=len(text))
    if not _ALLOWED.match(text):
        raise DataError(f"{kind} has characters the engine will not store", value=raw)
    return text


def is_valid_id(raw: str) -> bool:
    try:
        normalise_id(raw)
    except DataError:
        return False
    return True


@dataclass(frozen=True, slots=True, order=True)
class Identifier:
    """A normalised identifier that remembers what kind of thing it names."""

    value: str
    kind: str = "identifier"

    @classmethod
    def of(cls, raw: str, kind: str = "identifier") -> Identifier:
        return cls(normalise_id(raw, kind), kind)

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.value


@dataclass(frozen=True, slots=True, order=True)
class ChannelKey:
    """The pair that identifies one stream of readings."""

    meter_id: str
    channel_id: str

    @classmethod
    def of(cls, meter_id: str, channel_id: str) -> ChannelKey:
        return cls(normalise_id(meter_id, "meter id"), normalise_id(channel_id, "channel id"))

    @classmethod
    def parse(cls, text: str) -> ChannelKey:
        parts = str(text).split(":")
        if len(parts) != 2:
            raise DataError("channel key must be written meter:channel", value=text)
        return cls.of(parts[0], parts[1])

    def __str__(self) -> str:
        return f"{self.meter_id}:{self.channel_id}"


def sorted_ids(values: Iterable[str]) -> list[str]:
    """Sort identifiers deterministically, shortest first within a prefix."""

    return sorted(values, key=lambda v: (len(v), v))
