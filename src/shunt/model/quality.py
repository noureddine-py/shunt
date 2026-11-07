"""Data quality: how much of a figure was measured, and how much was filled in.

Every interval and every derived total carries a :class:`Quality`.  The rule
that matters is that quality only ever gets worse as data is combined: the
sum of an actual interval and an estimated one is estimated, and a period that
contains one missing interval cannot be described as fully measured.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum

from shunt.core.errors import DataError

__all__ = ["Quality", "worst", "QualityMix"]


class Quality(Enum):
    """How a value came to exist, ordered from most to least trustworthy."""

    ACTUAL = ("actual", 0, True, ("a", "measured", "valid"))
    EDITED = ("edited", 1, True, ("manual", "corrected"))
    ESTIMATED = ("estimated", 2, True, ("e", "est", "interpolated"))
    SUSPECT = ("suspect", 3, False, ("questionable", "flagged"))
    MISSING = ("missing", 4, False, ("gap", "null", "absent"))

    def __init__(self, label: str, rank: int, billable: bool, aliases: tuple[str, ...]) -> None:
        self.label = label
        self.rank = rank
        self.billable = billable
        self.aliases = aliases

    @classmethod
    def parse(cls, text: str) -> Quality:
        wanted = str(text).strip().lower()
        if not wanted:
            return cls.ACTUAL
        for member in cls:
            if member.label == wanted or wanted in member.aliases:
                return member
        raise DataError("unknown quality flag", value=text)

    def __lt__(self, other: Quality) -> bool:
        return self.rank < other.rank

    def __le__(self, other: Quality) -> bool:
        return self.rank <= other.rank

    @property
    def is_measured(self) -> bool:
        return self is Quality.ACTUAL

    @property
    def is_derived(self) -> bool:
        """Estimated and edited values exist but were not measured."""

        return self in (Quality.ESTIMATED, Quality.EDITED)

    @property
    def is_absent(self) -> bool:
        return self in (Quality.MISSING, Quality.SUSPECT)

    def combine(self, other: Quality) -> Quality:
        """The quality of a value derived from two others."""

        return self if self.rank >= other.rank else other


def worst(qualities: Iterable[Quality], default: Quality = Quality.ACTUAL) -> Quality:
    """The least trustworthy quality in ``qualities``."""

    result = default
    seen = False
    for quality in qualities:
        seen = True
        result = result.combine(quality)
    return result if seen else default


@dataclass(frozen=True, slots=True)
class QualityMix:
    """A count of each quality across a set of values."""

    counts: tuple[tuple[Quality, int], ...]

    @classmethod
    def of(cls, qualities: Iterable[Quality]) -> QualityMix:
        tally: dict[Quality, int] = {}
        for quality in qualities:
            tally[quality] = tally.get(quality, 0) + 1
        return cls(tuple(sorted(tally.items(), key=lambda kv: kv[0].rank)))

    @property
    def total(self) -> int:
        return sum(count for _, count in self.counts)

    @property
    def worst(self) -> Quality:
        return worst((quality for quality, _ in self.counts))

    def count_of(self, quality: Quality) -> int:
        for member, count in self.counts:
            if member is quality:
                return count
        return 0

    @property
    def measured(self) -> int:
        return self.count_of(Quality.ACTUAL)

    @property
    def is_complete(self) -> bool:
        """No value in the set is missing or suspect."""

        return all(quality.billable for quality, _ in self.counts)

    def coverage(self) -> float:
        """The share of values that were actually measured, in ``[0, 1]``."""

        if not self.total:
            return 0.0
        return self.measured / self.total

    def describe(self) -> str:
        if not self.counts:
            return "no data"
        return ", ".join(f"{quality.label}={count}" for quality, count in self.counts)
