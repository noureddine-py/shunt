"""Reading meter data: cumulative reads and interval records."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime

from ..core.identity import ChannelKey
from ..core.textio import read_records
from ..errors import IngestError
from ..model.channel import Channel
from ..model.enums import ReadType
from ..model.quality import Quality
from ..model.reading import IntervalRecord, RegisterRead
from ..series.frame import IntervalSeries
from .coerce import (
    field_date,
    field_decimal,
    field_enum,
    field_instant,
    field_int,
    field_text,
    located,
)
from .spec import spec_for

__all__ = [
    "parse_reads",
    "parse_intervals",
    "group_reads",
    "group_intervals",
    "series_for_channel",
]


def parse_reads(text: str) -> tuple[RegisterRead, ...]:
    """Read ``reads.csv``."""

    spec = spec_for("reads")
    _, rows = read_records(text, required=spec.required)
    reads: list[RegisterRead] = []
    for row in rows:
        with located(row):
            key = ChannelKey.of(field_text(row, "meter_id"), field_text(row, "channel_id"))
            reads.append(
                RegisterRead(
                    key=key,
                    read_on=field_date(row, "read_on"),
                    register=field_decimal(row, "register"),
                    read_type=field_enum(row, "read_type", ReadType.parse, ReadType.ACTUAL),
                    quality=field_enum(row, "quality", Quality.parse, Quality.ACTUAL),
                    read_at=field_instant(row, "read_at") if row.has("read_at") else None,
                    source=field_text(row, "source", ""),
                )
            )
    _reject_duplicate_reads(reads, [row.line for row in rows])
    return tuple(reads)


def _reject_duplicate_reads(reads: Sequence[RegisterRead], lines: Sequence[int]) -> None:
    seen: dict[tuple[str, str, str], int] = {}
    for read, line in zip(reads, lines):
        marker = (read.key.meter_id, read.key.channel_id, read.read_on.isoformat())
        if marker in seen:
            raise IngestError(
                "two reads for the same channel on the same day",
                channel=str(read.key),
                read_on=read.read_on.isoformat(),
                lines=[seen[marker], line],
            )
        seen[marker] = line


def parse_intervals(
    text: str,
    default_duration: int = 30,
    resolutions: Mapping[ChannelKey, int] | None = None,
) -> tuple[IntervalRecord, ...]:
    """Read ``intervals.csv``.

    Files from most head-end systems do not carry an interval length, because
    the length is a property of the meter rather than of the reading.  When
    the column is absent the channel's configured resolution is used, and
    ``default_duration`` is the last resort.
    """

    spec = spec_for("intervals")
    _, rows = read_records(text, required=spec.required)
    records: list[IntervalRecord] = []
    for row in rows:
        with located(row):
            key = ChannelKey.of(field_text(row, "meter_id"), field_text(row, "channel_id"))
            fallback = (resolutions or {}).get(key, default_duration)
            records.append(
                IntervalRecord(
                    key=key,
                    start=field_instant(row, "start"),
                    duration_minutes=field_int(row, "duration_minutes", fallback),
                    value=field_decimal(row, "value"),
                    quality=field_enum(row, "quality", Quality.parse, Quality.ACTUAL),
                    source=field_text(row, "source", ""),
                )
            )
    return tuple(records)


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


def series_for_channel(
    records: Mapping[ChannelKey, Sequence[IntervalRecord]],
    channel: Channel,
    start: datetime | None = None,
    end: datetime | None = None,
) -> IntervalSeries:
    """Build a dense series for one channel, gaps included.

    Asking for a channel with no data at all is not an error as long as the
    caller says what range it wanted: the result is a fully missing series,
    which validation and estimation can then act on.
    """

    items = records.get(channel.key, ())
    if not items:
        if start is None or end is None:
            raise IngestError("no interval data for channel", channel=str(channel.key))
        resolution = channel.resolution_minutes or 30
        return IntervalSeries.blank(start, end, resolution, channel.unit, channel.key)
    return IntervalSeries.from_records(
        list(items),
        start=start,
        end=end,
        resolution_minutes=channel.resolution_minutes,
        unit=channel.unit,
        key=channel.key,
    )
