"""Time handling for meter data.

Interval data is stamped in UTC and billed in local time, so the two have to
be kept apart deliberately.  The engine carries its own small time-zone model
rather than depending on a database: a standard offset plus an optional
daylight rule expressed as "the nth weekday of a month, at a wall-clock time".
That is enough to reproduce the transitions that matter for metering, and it
keeps the whole package dependency free.

Vocabulary used throughout:

``instant``
    a timezone-aware :class:`datetime.datetime` in UTC.
``wall``
    a naive :class:`datetime.datetime` read off a local clock.
``trading day``
    a local calendar day, which is 23, 24 or 25 hours long.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from .errors import ConfigError, DataError

__all__ = [
    "UTC",
    "DstRule",
    "TimeZoneSpec",
    "UTC_ZONE",
    "parse_instant",
    "parse_wall",
    "parse_date",
    "format_instant",
    "format_wall",
    "minutes_of_day",
    "add_months",
    "month_start",
    "month_end",
    "days_between",
    "iter_days",
    "floor_to",
    "ceil_to",
]

UTC = timezone.utc

_LAST = -1


def _nth_weekday(year: int, month: int, weekday: int, occurrence: int) -> date:
    """Return the ``occurrence``-th ``weekday`` of ``month``; -1 means last."""

    if not 1 <= month <= 12:
        raise ConfigError("month out of range", month=month)
    if not 0 <= weekday <= 6:
        raise ConfigError("weekday out of range", weekday=weekday)
    if occurrence == _LAST:
        if month == 12:
            cursor = date(year + 1, 1, 1) - timedelta(days=1)
        else:
            cursor = date(year, month + 1, 1) - timedelta(days=1)
        while cursor.weekday() != weekday:
            cursor -= timedelta(days=1)
        return cursor
    if not 1 <= occurrence <= 5:
        raise ConfigError("occurrence out of range", occurrence=occurrence)
    cursor = date(year, month, 1)
    while cursor.weekday() != weekday:
        cursor += timedelta(days=1)
    cursor += timedelta(days=7 * (occurrence - 1))
    if cursor.month != month:
        raise ConfigError("month has no such weekday occurrence", month=month, occurrence=occurrence)
    return cursor


@dataclass(frozen=True, slots=True)
class DstRule:
    """One end of a daylight-saving period, as a wall-clock rule."""

    month: int
    weekday: int
    occurrence: int
    minute_of_day: int = 120

    def wall_transition(self, year: int) -> datetime:
        day = _nth_weekday(year, self.month, self.weekday, self.occurrence)
        return datetime.combine(day, time()) + timedelta(minutes=self.minute_of_day)


@dataclass(frozen=True, slots=True)
class TimeZoneSpec:
    """A fixed standard offset with an optional daylight-saving rule."""

    name: str
    standard_offset_minutes: int
    dst_offset_minutes: int = 0
    dst_start: DstRule | None = None
    dst_end: DstRule | None = None

    def __post_init__(self) -> None:
        if abs(self.standard_offset_minutes) > 16 * 60:
            raise ConfigError("standard offset out of range", zone=self.name)
        if (self.dst_start is None) != (self.dst_end is None):
            raise ConfigError("a daylight rule needs both a start and an end", zone=self.name)
        if self.dst_start is not None and self.dst_offset_minutes == 0:
            raise ConfigError("a daylight rule needs a non-zero shift", zone=self.name)

    @property
    def observes_dst(self) -> bool:
        return self.dst_start is not None

    @property
    def standard_offset(self) -> timedelta:
        return timedelta(minutes=self.standard_offset_minutes)

    @property
    def daylight_offset(self) -> timedelta:
        return timedelta(minutes=self.standard_offset_minutes + self.dst_offset_minutes)

    def transitions(self, year: int) -> tuple[datetime, datetime] | None:
        """The two UTC instants at which the offset changes in ``year``."""

        if self.dst_start is None or self.dst_end is None:
            return None
        start_wall = self.dst_start.wall_transition(year)
        end_wall = self.dst_end.wall_transition(year)
        start_utc = (start_wall - self.standard_offset).replace(tzinfo=UTC)
        end_utc = (end_wall - self.daylight_offset).replace(tzinfo=UTC)
        return start_utc, end_utc

    def is_daylight(self, instant: datetime) -> bool:
        instant = _require_aware(instant)
        bounds = self.transitions(instant.year)
        if bounds is None:
            return False
        start, end = bounds
        if start <= end:
            return start <= instant < end
        return instant >= start or instant < end

    def offset_at(self, instant: datetime) -> timedelta:
        return self.daylight_offset if self.is_daylight(instant) else self.standard_offset

    def to_wall(self, instant: datetime) -> datetime:
        """Convert a UTC instant into a naive local wall time."""

        instant = _require_aware(instant)
        return (instant + self.offset_at(instant)).replace(tzinfo=None)

    def from_wall(self, wall: datetime, prefer_daylight: bool = True) -> datetime:
        """Convert a naive local wall time into a UTC instant.

        A wall time can be missing (the hour a spring-forward skips) or
        ambiguous (the hour an autumn fall-back repeats).  Missing times are an
        error; ambiguous ones resolve to the daylight reading unless
        ``prefer_daylight`` says otherwise.
        """

        if wall.tzinfo is not None:
            raise DataError("expected a naive wall time", value=wall.isoformat())
        candidates = []
        for offset in _distinct(self.standard_offset, self.daylight_offset):
            instant = (wall - offset).replace(tzinfo=UTC)
            if self.offset_at(instant) == offset:
                candidates.append(instant)
        if not candidates:
            raise DataError(
                "wall time does not exist in this zone",
                zone=self.name,
                value=wall.isoformat(),
            )
        if len(candidates) == 1:
            return candidates[0]
        candidates.sort()
        return candidates[0] if prefer_daylight else candidates[1]

    def day_start(self, day: date) -> datetime:
        """The UTC instant at which a local calendar day begins.

        Usually local midnight. In a zone that springs forward at midnight
        (``DstRule(minute_of_day=0)``, as some do), midnight never happens on
        that day; the day begins when the clocks jump, its first instant.
        """

        midnight = datetime.combine(day, time())
        try:
            return self.from_wall(midnight)
        except DataError:
            bounds = self.transitions(day.year)
            if bounds is not None:
                jump = bounds[0]
                skipped_from = (jump + self.standard_offset).replace(tzinfo=None)
                if skipped_from <= midnight < skipped_from + timedelta(minutes=self.dst_offset_minutes):
                    return jump
            raise

    def day_length(self, day: date) -> timedelta:
        """How long a local day is; 23 or 25 hours across a transition."""

        return self.day_start(day + timedelta(days=1)) - self.day_start(day)

    def local_date(self, instant: datetime) -> date:
        return self.to_wall(instant).date()


#: The trivial zone, used whenever data is already stated in UTC.
UTC_ZONE = TimeZoneSpec("UTC", 0)


def _distinct(*offsets: timedelta) -> list[timedelta]:
    seen: list[timedelta] = []
    for offset in offsets:
        if offset not in seen:
            seen.append(offset)
    return seen


def _require_aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise DataError("expected a timezone-aware instant", value=value.isoformat())
    return value.astimezone(UTC)


def parse_instant(text: str) -> datetime:
    """Parse an ISO-8601 timestamp into a UTC instant."""

    raw = text.strip()
    if not raw:
        raise DataError("empty timestamp")
    normalised = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        parsed = datetime.fromisoformat(normalised)
    except ValueError as exc:
        raise DataError("not an ISO-8601 timestamp", value=text) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def parse_wall(text: str) -> datetime:
    """Parse a local timestamp that carries no offset."""

    raw = text.strip()
    if not raw:
        raise DataError("empty timestamp")
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise DataError("not an ISO-8601 local timestamp", value=text) from exc
    if parsed.tzinfo is not None:
        raise DataError("expected a timestamp without an offset", value=text)
    return parsed


def parse_date(text: str) -> date:
    raw = text.strip()
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise DataError("not an ISO-8601 date", value=text) from exc


def format_instant(instant: datetime) -> str:
    return _require_aware(instant).strftime("%Y-%m-%dT%H:%M:%SZ")


def format_wall(wall: datetime) -> str:
    return wall.strftime("%Y-%m-%dT%H:%M:%S")


def minutes_of_day(wall: datetime) -> int:
    return wall.hour * 60 + wall.minute


def add_months(anchor: date, months: int) -> date:
    """Add whole months, clamping to the end of a short month."""

    total = anchor.month - 1 + months
    year = anchor.year + total // 12
    month = total % 12 + 1
    day = min(anchor.day, _days_in_month(year, month))
    return date(year, month, day)


def _days_in_month(year: int, month: int) -> int:
    if month == 12:
        return 31
    return (date(year, month + 1, 1) - date(year, month, 1)).days


def month_start(anchor: date) -> date:
    return date(anchor.year, anchor.month, 1)


def month_end(anchor: date) -> date:
    return date(anchor.year, anchor.month, _days_in_month(anchor.year, anchor.month))


def days_between(start: date, end: date) -> int:
    """Whole days from ``start`` up to but not including ``end``."""

    return (end - start).days


def iter_days(start: date, end: date) -> Iterator[date]:
    """Yield each local date in ``[start, end)``."""

    if end < start:
        raise DataError("date range runs backwards", start=start.isoformat(), end=end.isoformat())
    cursor = start
    while cursor < end:
        yield cursor
        cursor += timedelta(days=1)


def floor_to(instant: datetime, resolution: timedelta) -> datetime:
    """Round an instant down to a multiple of ``resolution`` from the epoch."""

    instant = _require_aware(instant)
    step = int(resolution.total_seconds())
    if step <= 0:
        raise DataError("resolution must be positive", seconds=step)
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    elapsed = int((instant - epoch).total_seconds())
    return epoch + timedelta(seconds=elapsed - elapsed % step)


def ceil_to(instant: datetime, resolution: timedelta) -> datetime:
    floored = floor_to(instant, resolution)
    return floored if floored == instant else floored + resolution
