"""Reading meter data: cumulative reads and interval records."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime

from shunt.core.identity import ChannelKey
from shunt.core.textio import read_records
from shunt.errors import IngestError
from shunt.model.channel import Channel
from shunt.model.enums import ReadType
from shunt.model.quality import Quality
from shunt.model.reading import IntervalRecord, RegisterRead
from shunt.series.frame import IntervalSeries
from shunt.timeutil import floor_to, format_instant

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

    Rows that cannot be laid on the channel's grid are refused here, where
    the line is known, rather than when a series is built from them: two
    rows for one interval (usually a file loaded twice, or local timestamps
    repeating across an autumn transition), a length that is not the
    channel's, and a start between two interval boundaries.
    """

    spec = spec_for("intervals")
    _, rows = read_records(text, required=spec.required)
    records: list[IntervalRecord] = []
    first_line: dict[tuple[ChannelKey, datetime], int] = {}
    for row in rows:
        with located(row):
            key = ChannelKey.of(field_text(row, "meter_id"), field_text(row, "channel_id"))
            expected = (resolutions or {}).get(key)
            record = IntervalRecord(
                key=key,
                start=field_instant(row, "start"),
                duration_minutes=field_int(row, "duration_minutes", expected or default_duration),
                value=field_decimal(row, "value"),
                quality=field_enum(row, "quality", Quality.parse, Quality.ACTUAL),
                source=field_text(row, "source", ""),
            )
            _check_grid(record, expected)
            marker = (key, record.start)
            if marker in first_line:
                raise IngestError(
                    "two interval rows for the same channel and start",
                    channel=str(key),
                    start=format_instant(record.start),
                    lines=[first_line[marker], row.line],
                )
            first_line[marker] = row.line
            records.append(record)
    return tuple(records)


def _check_grid(record: IntervalRecord, expected: int | None) -> None:
    if expected is not None and record.duration_minutes != expected:
        raise IngestError(
            "interval length does not match the channel resolution",
            channel=str(record.key),
            expected=expected,
            found=record.duration_minutes,
        )
    if 1440 % record.duration_minutes:
        raise IngestError(
            "interval length must divide a day evenly",
            channel=str(record.key),
            minutes=record.duration_minutes,
        )
    if floor_to(record.start, record.duration) != record.start:
        raise IngestError(
            "interval does not start on an interval boundary",
            channel=str(record.key),
            start=format_instant(record.start),
            minutes=record.duration_minutes,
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
        return IntervalSeries.blank(start, end, resolution, channel.engineering_unit, channel.key)
    return IntervalSeries.from_records(
        list(items),
        start=start,
        end=end,
        resolution_minutes=channel.resolution_minutes,
        unit=channel.engineering_unit,
        key=channel.key,
    )
