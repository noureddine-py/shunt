"""Load shapes: what an average day looks like.

A load shape is the mean of every day of a series, slot by slot.  It is the
input to profiling, the quickest way to see that a site has changed its
behaviour, and the basis of the "typical day" charts an operator looks at
first.  Days that are not whole — the first and last of a series, and the
two daylight-transition days — are left out rather than averaged in short.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from shunt.core.errors import SeriesError
from shunt.core.timeutil import TimeZoneSpec
from shunt.domain.enums import DayType
from shunt.domain.quality import Quality
from shunt.engine.series.aggregate import group_by_day
from shunt.engine.series.frame import IntervalSeries
from shunt.engine.settlement.profile import LoadProfile

__all__ = ["LoadShape", "average_shape", "shape_by_day_type"]


@dataclass(frozen=True, slots=True)
class LoadShape:
    """The mean value of each slot of a day, across the days observed."""

    resolution_minutes: int
    slots: tuple[Decimal, ...]
    day_count: int
    day_type: DayType | None = None

    def __post_init__(self) -> None:
        expected = 1440 // self.resolution_minutes
        if len(self.slots) != expected:
            raise SeriesError(
                "load shape has the wrong number of slots",
                expected=expected,
                found=len(self.slots),
            )

    @property
    def total(self) -> Decimal:
        return sum(self.slots, Decimal(0))

    @property
    def peak_slot(self) -> int:
        return max(range(len(self.slots)), key=lambda index: self.slots[index])

    @property
    def peak_value(self) -> Decimal:
        return self.slots[self.peak_slot]

    @property
    def base_load(self) -> Decimal:
        """The lowest slot: what the site draws when nothing is happening."""

        return min(self.slots)

    @property
    def peak_time(self) -> str:
        minute = self.peak_slot * self.resolution_minutes
        return f"{minute // 60:02d}:{minute % 60:02d}"

    def load_factor(self) -> Decimal:
        if self.peak_value == 0:
            return Decimal(0)
        return (self.total / Decimal(len(self.slots))) / self.peak_value

    def normalised(self) -> tuple[Decimal, ...]:
        total = self.total
        if total == 0:
            return tuple(Decimal(0) for _ in self.slots)
        return tuple(value / total for value in self.slots)

    def to_profile(self, code: str, day_types: Sequence[DayType] = ()) -> LoadProfile:
        """Turn an observed shape into a load profile for settlement."""

        targets = tuple(day_types) or (self.day_type or DayType.WEEKDAY,)
        shape = self.normalised()
        return LoadProfile(
            code=code,
            resolution_minutes=self.resolution_minutes,
            shapes=tuple((day_type, shape) for day_type in targets),
        )

    def describe(self) -> str:
        label = self.day_type.label if self.day_type else "all days"
        return (
            f"{label}: {self.day_count} days, peak {self.peak_value} at {self.peak_time}, "
            f"base {self.base_load}"
        )


def _whole_days(
    series: IntervalSeries,
    zone: TimeZoneSpec,
    keep: Callable[[date], bool] | None = None,
) -> list[IntervalSeries]:
    expected = 1440 // series.resolution_minutes
    days = []
    for day, window in group_by_day(series, zone):
        if window.count != expected:
            continue
        if keep is not None and not keep(day):
            continue
        days.append(window)
    return days


def average_shape(
    series: IntervalSeries,
    zone: TimeZoneSpec,
    keep: Callable[[date], bool] | None = None,
    require_billable: bool = True,
) -> LoadShape:
    """The mean of every whole day in the series."""

    days = _whole_days(series, zone, keep)
    slot_count = 1440 // series.resolution_minutes
    totals = [Decimal(0)] * slot_count
    counts = [0] * slot_count
    used = 0
    for window in days:
        if require_billable and not window.is_complete():
            continue
        used += 1
        for slot, (value, quality) in enumerate(zip(window.values, window.qualities)):
            if require_billable and not quality.billable:
                continue
            totals[slot] += value
            counts[slot] += 1
    slots = tuple(
        totals[slot] / Decimal(counts[slot]) if counts[slot] else Decimal(0) for slot in range(slot_count)
    )
    return LoadShape(series.resolution_minutes, slots, used)


def shape_by_day_type(
    series: IntervalSeries,
    zone: TimeZoneSpec,
    classifier: Callable[[date], DayType],
) -> dict[DayType, LoadShape]:
    """One shape per kind of day, as a settlement profile needs."""

    shapes: dict[DayType, LoadShape] = {}
    for day_type in DayType:
        shape = average_shape(series, zone, keep=_days_of(classifier, day_type))
        if shape.day_count:
            shapes[day_type] = LoadShape(
                shape.resolution_minutes,
                shape.slots,
                shape.day_count,
                day_type,
            )
    return shapes


def _days_of(classifier: Callable[[date], DayType], wanted: DayType) -> Callable[[date], bool]:
    """A filter for one kind of day, bound now rather than when it is called."""

    def keep(day: date) -> bool:
        return classifier(day) is wanted

    return keep


def shape_quality(series: IntervalSeries) -> Quality:
    """The worst quality behind a shape, so a chart can be labelled honestly."""

    return series.worst_quality()
