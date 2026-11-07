"""The interval series: a dense, immutable run of equal-length intervals.

Everything downstream of ingest works on :class:`IntervalSeries` rather than
on loose records.  Dense is the point: a gap in the data is an interval whose
quality is :data:`~shunt.domain.quality.Quality.MISSING`, not an absent index.
Validation, estimation and billing all need to know *where* the holes are, and
a sparse structure loses that.

A series is stamped in UTC and aligned to the resolution grid measured from
the epoch, so two series of the same resolution always line up on the same
boundaries and can be combined index by index.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

from shunt.core.errors import SeriesError
from shunt.core.identity import ChannelKey
from shunt.core.timeutil import UTC, floor_to
from shunt.core.units import Quantity, Unit, to_decimal
from shunt.domain.quality import Quality, QualityMix, worst
from shunt.domain.reading import IntervalRecord

__all__ = ["Interval", "IntervalSeries"]


@dataclass(frozen=True, slots=True)
class Interval:
    """One interval of a series, resolved out of the parallel arrays."""

    start: datetime
    duration_minutes: int
    value: Decimal
    quality: Quality

    @property
    def end(self) -> datetime:
        return self.start + timedelta(minutes=self.duration_minutes)

    @property
    def is_billable(self) -> bool:
        return self.quality.billable

    def contains(self, instant: datetime) -> bool:
        return self.start <= instant < self.end


@dataclass(frozen=True, slots=True)
class IntervalSeries:
    """Values and qualities on a fixed grid, starting at ``start``."""

    start: datetime
    resolution_minutes: int
    values: tuple[Decimal, ...] = field(default_factory=tuple)
    qualities: tuple[Quality, ...] = field(default_factory=tuple)
    unit: Unit = Unit.KWH
    key: ChannelKey | None = None

    def __post_init__(self) -> None:
        if self.start.tzinfo is None:
            raise SeriesError("series start must be timezone aware")
        start = self.start.astimezone(UTC)
        object.__setattr__(self, "start", start)
        if self.resolution_minutes <= 0 or 1440 % self.resolution_minutes:
            raise SeriesError("resolution must divide a day evenly", resolution=self.resolution_minutes)
        if floor_to(start, self.resolution) != start:
            raise SeriesError(
                "series start is not on the resolution grid",
                start=start.isoformat(),
                resolution=self.resolution_minutes,
            )
        object.__setattr__(self, "values", tuple(to_decimal(v) for v in self.values))
        if not self.qualities:
            object.__setattr__(self, "qualities", tuple(Quality.ACTUAL for _ in self.values))
        elif len(self.qualities) != len(self.values):
            raise SeriesError(
                "values and qualities have different lengths",
                values=len(self.values),
                qualities=len(self.qualities),
            )

    # ------------------------------------------------------------------
    # construction
    # ------------------------------------------------------------------
    @classmethod
    def empty(
        cls,
        start: datetime,
        resolution_minutes: int,
        unit: Unit = Unit.KWH,
        key: ChannelKey | None = None,
    ) -> IntervalSeries:
        return cls(start, resolution_minutes, (), (), unit, key)

    @classmethod
    def constant(
        cls,
        start: datetime,
        resolution_minutes: int,
        count: int,
        value: object = 0,
        quality: Quality = Quality.ACTUAL,
        unit: Unit = Unit.KWH,
        key: ChannelKey | None = None,
    ) -> IntervalSeries:
        """A series of ``count`` identical intervals."""

        if count < 0:
            raise SeriesError("interval count must not be negative", count=count)
        amount = to_decimal(value)
        return cls(
            start,
            resolution_minutes,
            tuple(amount for _ in range(count)),
            tuple(quality for _ in range(count)),
            unit,
            key,
        )

    @classmethod
    def blank(
        cls,
        start: datetime,
        end: datetime,
        resolution_minutes: int,
        unit: Unit = Unit.KWH,
        key: ChannelKey | None = None,
    ) -> IntervalSeries:
        """A fully missing series covering ``[start, end)``."""

        count = _interval_count(start, end, resolution_minutes)
        return cls.constant(start, resolution_minutes, count, 0, Quality.MISSING, unit, key)

    @classmethod
    def from_values(
        cls,
        start: datetime,
        resolution_minutes: int,
        values: Iterable[object],
        quality: Quality = Quality.ACTUAL,
        unit: Unit = Unit.KWH,
        key: ChannelKey | None = None,
    ) -> IntervalSeries:
        materialised = tuple(to_decimal(value) for value in values)
        return cls(
            start,
            resolution_minutes,
            materialised,
            tuple(quality for _ in materialised),
            unit,
            key,
        )

    @classmethod
    def from_records(
        cls,
        records: Sequence[IntervalRecord],
        start: datetime | None = None,
        end: datetime | None = None,
        resolution_minutes: int | None = None,
        unit: Unit = Unit.KWH,
        key: ChannelKey | None = None,
    ) -> IntervalSeries:
        """Lay sparse records onto a dense grid, leaving holes as missing.

        Records that land on the same interval are an error rather than a
        silent overwrite: duplicate meter data usually means two files were
        loaded twice, and adding them together would double a bill.
        """

        if not records and (start is None or end is None or resolution_minutes is None):
            raise SeriesError("cannot infer the shape of a series from no records")
        ordered = sorted(records, key=lambda record: record.start)
        resolution = resolution_minutes or ordered[0].duration_minutes
        for record in ordered:
            if record.duration_minutes != resolution:
                raise SeriesError(
                    "record duration does not match the series resolution",
                    expected=resolution,
                    found=record.duration_minutes,
                    at=record.start.isoformat(),
                )
        first = start or ordered[0].start
        last = end or (ordered[-1].start + timedelta(minutes=resolution))
        series_key = key or (ordered[0].key if ordered else None)
        count = _interval_count(first, last, resolution)
        values = [Decimal(0)] * count
        qualities = [Quality.MISSING] * count
        step = timedelta(minutes=resolution)
        for record in ordered:
            if record.start < first or record.start >= last:
                continue
            offset = int((record.start - first) / step)
            if qualities[offset] is not Quality.MISSING:
                raise SeriesError(
                    "duplicate record for one interval",
                    channel=str(record.key),
                    at=record.start.isoformat(),
                )
            values[offset] = record.value
            qualities[offset] = record.quality
        return cls(first, resolution, tuple(values), tuple(qualities), unit, series_key)

    # ------------------------------------------------------------------
    # shape
    # ------------------------------------------------------------------
    @property
    def resolution(self) -> timedelta:
        return timedelta(minutes=self.resolution_minutes)

    @property
    def count(self) -> int:
        return len(self.values)

    @property
    def end(self) -> datetime:
        return self.start + self.resolution * self.count

    @property
    def duration(self) -> timedelta:
        return self.resolution * self.count

    @property
    def is_empty(self) -> bool:
        return not self.values

    @property
    def hours_per_interval(self) -> Decimal:
        return Decimal(self.resolution_minutes) / Decimal(60)

    def __len__(self) -> int:
        return len(self.values)

    def __iter__(self) -> Iterator[Interval]:
        return self.intervals()

    def intervals(self) -> Iterator[Interval]:
        step = self.resolution
        cursor = self.start
        for value, quality in zip(self.values, self.qualities):
            yield Interval(cursor, self.resolution_minutes, value, quality)
            cursor += step

    def starts(self) -> Iterator[datetime]:
        cursor = self.start
        for _ in self.values:
            yield cursor
            cursor += self.resolution

    # ------------------------------------------------------------------
    # access
    # ------------------------------------------------------------------
    def at(self, index: int) -> Interval:
        if not -self.count <= index < self.count:
            raise SeriesError("interval index out of range", index=index, count=self.count)
        position = index if index >= 0 else self.count + index
        return Interval(
            self.start + self.resolution * position,
            self.resolution_minutes,
            self.values[position],
            self.qualities[position],
        )

    def index_of(self, instant: datetime) -> int:
        """The index of the interval containing ``instant``."""

        if instant.tzinfo is None:
            raise SeriesError("instant must be timezone aware")
        moment = instant.astimezone(UTC)
        if not self.covers(moment):
            raise SeriesError(
                "instant is outside the series",
                instant=moment.isoformat(),
                start=self.start.isoformat(),
                end=self.end.isoformat(),
            )
        return int((moment - self.start) / self.resolution)

    def covers(self, instant: datetime) -> bool:
        moment = instant.astimezone(UTC)
        return self.start <= moment < self.end

    def value_at(self, instant: datetime) -> Decimal:
        return self.values[self.index_of(instant)]

    def quality_at(self, instant: datetime) -> Quality:
        return self.qualities[self.index_of(instant)]

    def quantity_at(self, instant: datetime) -> Quantity:
        return Quantity(self.value_at(instant), self.unit)

    # ------------------------------------------------------------------
    # derivation
    # ------------------------------------------------------------------
    def with_values(
        self,
        values: Iterable[object],
        qualities: Iterable[Quality] | None = None,
    ) -> IntervalSeries:
        materialised = tuple(to_decimal(value) for value in values)
        if qualities is None:
            new_qualities = self.qualities if len(materialised) == self.count else None
        else:
            new_qualities = tuple(qualities)
        return IntervalSeries(
            self.start,
            self.resolution_minutes,
            materialised,
            new_qualities or tuple(Quality.ACTUAL for _ in materialised),
            self.unit,
            self.key,
        )

    def map_values(self, function: Callable[[Decimal], object]) -> IntervalSeries:
        return self.with_values(function(value) for value in self.values)

    def with_quality(self, quality: Quality) -> IntervalSeries:
        return self.with_values(self.values, tuple(quality for _ in self.values))

    def with_unit(self, unit: Unit) -> IntervalSeries:
        return IntervalSeries(self.start, self.resolution_minutes, self.values, self.qualities, unit, self.key)

    def with_key(self, key: ChannelKey | None) -> IntervalSeries:
        return IntervalSeries(self.start, self.resolution_minutes, self.values, self.qualities, self.unit, key)

    def replace_at(self, index: int, value: object, quality: Quality | None = None) -> IntervalSeries:
        if not 0 <= index < self.count:
            raise SeriesError("interval index out of range", index=index, count=self.count)
        values = list(self.values)
        qualities = list(self.qualities)
        values[index] = to_decimal(value)
        if quality is not None:
            qualities[index] = quality
        return self.with_values(values, qualities)

    def slice_between(self, start: datetime, end: datetime) -> IntervalSeries:
        """The part of the series inside ``[start, end)``, grid-aligned."""

        if end < start:
            raise SeriesError("slice runs backwards")
        lower = max(self.start, start.astimezone(UTC))
        upper = min(self.end, end.astimezone(UTC))
        if upper <= lower:
            return IntervalSeries.empty(
                floor_to(lower, self.resolution),
                self.resolution_minutes,
                self.unit,
                self.key,
            )
        first = int((floor_to(lower, self.resolution) - self.start) / self.resolution)
        last = int((floor_to(upper - timedelta(microseconds=1), self.resolution) - self.start) / self.resolution) + 1
        return IntervalSeries(
            self.start + self.resolution * first,
            self.resolution_minutes,
            self.values[first:last],
            self.qualities[first:last],
            self.unit,
            self.key,
        )

    def head(self, count: int) -> IntervalSeries:
        return self.slice_between(self.start, self.start + self.resolution * max(count, 0))

    def tail(self, count: int) -> IntervalSeries:
        taken = max(0, min(count, self.count))
        return self.slice_between(self.end - self.resolution * taken, self.end)

    def concat(self, other: IntervalSeries) -> IntervalSeries:
        """Join a series that starts exactly where this one ends."""

        if other.resolution_minutes != self.resolution_minutes:
            raise SeriesError(
                "cannot join series of different resolutions",
                left=self.resolution_minutes,
                right=other.resolution_minutes,
            )
        if other.unit is not self.unit:
            raise SeriesError("cannot join series of different units", left=self.unit.symbol, right=other.unit.symbol)
        if self.is_empty:
            return other
        if other.is_empty:
            return self
        if other.start != self.end:
            raise SeriesError(
                "series are not contiguous",
                left_end=self.end.isoformat(),
                right_start=other.start.isoformat(),
            )
        return IntervalSeries(
            self.start,
            self.resolution_minutes,
            self.values + other.values,
            self.qualities + other.qualities,
            self.unit,
            self.key if self.key == other.key else None,
        )

    def extend_to(self, end: datetime) -> IntervalSeries:
        """Pad the series with missing intervals up to ``end``."""

        target = end.astimezone(UTC)
        if target <= self.end:
            return self
        padding = IntervalSeries.blank(self.end, target, self.resolution_minutes, self.unit, self.key)
        return self.concat(padding)

    # ------------------------------------------------------------------
    # summary
    # ------------------------------------------------------------------
    def total(self) -> Quantity:
        """The sum of every interval, billable or not."""

        return Quantity(sum(self.values, Decimal(0)), self.unit)

    def billable_total(self) -> Quantity:
        return Quantity(
            sum(
                (value for value, quality in zip(self.values, self.qualities) if quality.billable),
                Decimal(0),
            ),
            self.unit,
        )

    def maximum(self) -> Decimal:
        billable = [value for value, quality in zip(self.values, self.qualities) if quality.billable]
        return max(billable) if billable else Decimal(0)

    def minimum(self) -> Decimal:
        billable = [value for value, quality in zip(self.values, self.qualities) if quality.billable]
        return min(billable) if billable else Decimal(0)

    def quality_mix(self) -> QualityMix:
        return QualityMix.of(self.qualities)

    def worst_quality(self) -> Quality:
        return worst(self.qualities)

    def is_complete(self) -> bool:
        return all(quality.billable for quality in self.qualities)

    def to_records(self, key: ChannelKey | None = None) -> tuple[IntervalRecord, ...]:
        target = key or self.key
        if target is None:
            raise SeriesError("cannot make records from a series with no channel key")
        return tuple(
            IntervalRecord(target, interval.start, self.resolution_minutes, interval.value, interval.quality)
            for interval in self.intervals()
        )

    def describe(self) -> str:
        name = str(self.key) if self.key else "unkeyed"
        return (
            f"{name} {self.start.isoformat()}..{self.end.isoformat()} "
            f"{self.count}x{self.resolution_minutes}min {self.unit.symbol}"
        )


def _interval_count(start: datetime, end: datetime, resolution_minutes: int) -> int:
    if end < start:
        raise SeriesError("series range runs backwards", start=start.isoformat(), end=end.isoformat())
    step = timedelta(minutes=resolution_minutes)
    span = end - start
    count, remainder = divmod(int(span.total_seconds()), int(step.total_seconds()))
    if remainder:
        raise SeriesError(
            "range is not a whole number of intervals",
            start=start.isoformat(),
            end=end.isoformat(),
            resolution=resolution_minutes,
        )
    return count
