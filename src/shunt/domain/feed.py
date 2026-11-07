"""A feed: the reference data and the meter data, held together.

This is what every use case works from.  It is a domain object, not a file
format: the CSV loader in :mod:`shunt.ingest` builds one, and so could a
database adapter or a test, without billing or settlement knowing which.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from shunt.core.diagnostics import DiagnosticLog
from shunt.core.identity import ChannelKey

from .reading import IntervalRecord, RegisterRead
from .reference import ReferenceData

__all__ = ["Feed", "group_reads", "group_intervals"]


@dataclass(slots=True)
class Feed:
    """Reference data and meter data, loaded together."""

    reference: ReferenceData
    reads: tuple[RegisterRead, ...] = field(default_factory=tuple)
    intervals: tuple[IntervalRecord, ...] = field(default_factory=tuple)
    diagnostics: DiagnosticLog = field(default_factory=DiagnosticLog)

    def reads_by_channel(self) -> dict[ChannelKey, tuple[RegisterRead, ...]]:
        return group_reads(self.reads)

    def intervals_by_channel(self) -> dict[ChannelKey, tuple[IntervalRecord, ...]]:
        return group_intervals(self.intervals)

    @property
    def has_interval_data(self) -> bool:
        return bool(self.intervals)

    def describe(self) -> str:
        return (
            f"{self.reference.describe()}; {len(self.reads)} reads, "
            f"{len(self.intervals)} intervals, {len(self.diagnostics)} diagnostics"
        )


def group_reads(reads: Iterable[RegisterRead]) -> dict[ChannelKey, tuple[RegisterRead, ...]]:
    """Group reads by channel, each group ordered as consumption needs it."""

    grouped: dict[ChannelKey, list[RegisterRead]] = {}
    for read in reads:
        grouped.setdefault(read.key, []).append(read)
    return {key: tuple(sorted(items, key=lambda r: r.sort_key())) for key, items in grouped.items()}


def group_intervals(records: Iterable[IntervalRecord]) -> dict[ChannelKey, tuple[IntervalRecord, ...]]:
    """Group interval records by channel, each group ordered by start."""

    grouped: dict[ChannelKey, list[IntervalRecord]] = {}
    for record in records:
        grouped.setdefault(record.key, []).append(record)
    return {key: tuple(sorted(items, key=lambda r: r.start)) for key, items in grouped.items()}
