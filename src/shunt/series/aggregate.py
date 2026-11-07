"""Aggregation: turning a series into the numbers a bill is made of.

Grouping happens in local time.  A "day" here is a local calendar day, which
is 23 or 25 hours long twice a year, and a time-of-use period is whatever the
tariff calendar says it is at the local wall time an interval *starts*.  The
start is the convention throughout: an interval belongs to the period it
begins in, even if the boundary falls inside it.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from shunt.core.errors import SeriesError
from shunt.core.timeutil import TimeZoneSpec
from shunt.core.units import Quantity, Unit
from shunt.model.calendarspec import TouCalendar
from shunt.model.enums import DayType
from shunt.model.quality import Quality, QualityMix

from .frame import IntervalSeries

__all__ = [
    "PeriodTotal",
    "TotalsByPeriod",
    "PeakResult",
    "total_between",
    "group_by_day",
    "daily_totals",
    "monthly_totals",
    "totals_by_period",
    "totals_by_day_type",
    "peak_interval",
    "rolling_sum",
    "rolling_demand",
    "peak_demand",
    "load_factor",
    "coincident_demand",
]


@dataclass(frozen=True, slots=True)
class PeriodTotal:
    """A labelled total and the quality of the data behind it."""

    label: str
    quantity: Quantity
    mix: QualityMix
    interval_count: int

    @property
    def is_complete(self) -> bool:
        return self.mix.is_complete

    def describe(self) -> str:
        return f"{self.label}: {self.quantity.format()} over {self.interval_count} intervals ({self.mix.describe()})"


class TotalsByPeriod:
    """Totals keyed by period name, in the order the periods were first seen."""

    __slots__ = ("_totals", "_unit")

    def __init__(self, totals: tuple[PeriodTotal, ...], unit: Unit = Unit.KWH) -> None:
        self._totals = totals
        self._unit = unit

    @property
    def labels(self) -> tuple[str, ...]:
        return tuple(total.label for total in self._totals)

    @property
    def unit(self) -> Unit:
        return self._unit

    def get(self, label: str) -> PeriodTotal | None:
        for total in self._totals:
            if total.label == label:
                return total
        return None

    def require(self, label: str) -> PeriodTotal:
        total = self.get(label)
        if total is None:
            raise SeriesError("no total for this period", period=label, known=list(self.labels))
        return total

    def quantity(self, label: str) -> Quantity:
        total = self.get(label)
        return total.quantity if total else Quantity.zero(self._unit)

    def grand_total(self) -> Quantity:
        result = Quantity.zero(self._unit)
        for total in self._totals:
            result = result + total.quantity
        return result

    def is_complete(self) -> bool:
        return all(total.is_complete for total in self._totals)

    def __iter__(self) -> Iterator[PeriodTotal]:
        return iter(self._totals)

    def __len__(self) -> int:
        return len(self._totals)

    def describe(self) -> str:
        return "; ".join(total.describe() for total in self._totals)


@dataclass(frozen=True, slots=True)
class PeakResult:
    """The largest value in a series and where it happened."""

    value: Decimal
    start: datetime | None
    index: int
    quality: Quality = Quality.ACTUAL

    @property
    def found(self) -> bool:
        return self.start is not None

    def as_quantity(self, unit: Unit = Unit.KW) -> Quantity:
        return Quantity(self.value, unit)


def total_between(series: IntervalSeries, start: datetime, end: datetime) -> Quantity:
    return series.slice_between(start, end).billable_total()


def group_by_day(series: IntervalSeries, zone: TimeZoneSpec) -> list[tuple[date, IntervalSeries]]:
    """Split a series into local calendar days."""

    if series.is_empty:
        return []
    groups: list[tuple[date, IntervalSeries]] = []
    day = zone.local_date(series.start)
    while True:
        day_start = zone.day_start(day)
        day_end = zone.day_start(day + timedelta(days=1))
        if day_start >= series.end:
            break
        window = series.slice_between(max(day_start, series.start), min(day_end, series.end))
        if not window.is_empty:
            groups.append((day, window))
        day += timedelta(days=1)
    return groups


def daily_totals(series: IntervalSeries, zone: TimeZoneSpec) -> list[PeriodTotal]:
    return [
        PeriodTotal(day.isoformat(), window.billable_total(), window.quality_mix(), window.count)
        for day, window in group_by_day(series, zone)
    ]


def monthly_totals(series: IntervalSeries, zone: TimeZoneSpec) -> list[PeriodTotal]:
    buckets: dict[str, list[IntervalSeries]] = {}
    order: list[str] = []
    for day, window in group_by_day(series, zone):
        label = f"{day.year:04d}-{day.month:02d}"
        if label not in buckets:
            buckets[label] = []
            order.append(label)
        buckets[label].append(window)
    totals: list[PeriodTotal] = []
    for label in order:
        windows = buckets[label]
        quantity = Quantity.zero(series.unit)
        qualities: list[Quality] = []
        count = 0
        for window in windows:
            quantity = quantity + window.billable_total()
            qualities.extend(window.qualities)
            count += window.count
        totals.append(PeriodTotal(label, quantity, QualityMix.of(qualities), count))
    return totals


def totals_by_period(
    series: IntervalSeries,
    calendar: TouCalendar,
    zone: TimeZoneSpec,
) -> TotalsByPeriod:
    """Split a series across the calendar's time-of-use periods."""

    sums: dict[str, Decimal] = {}
    marks: dict[str, list[Quality]] = {}
    order: list[str] = []
    for interval in series.intervals():
        wall = zone.to_wall(interval.start)
        period = calendar.period_at(wall)
        if period not in sums:
            sums[period] = Decimal(0)
            marks[period] = []
            order.append(period)
        marks[period].append(interval.quality)
        if interval.quality.billable:
            sums[period] += interval.value
    totals = tuple(
        PeriodTotal(period, Quantity(sums[period], series.unit), QualityMix.of(marks[period]), len(marks[period]))
        for period in order
    )
    return TotalsByPeriod(totals, series.unit)


def totals_by_day_type(
    series: IntervalSeries,
    calendar: TouCalendar,
    zone: TimeZoneSpec,
) -> TotalsByPeriod:
    """Split a series by the kind of day each interval falls on."""

    sums: dict[str, Decimal] = {}
    marks: dict[str, list[Quality]] = {}
    order: list[str] = []
    for day, window in group_by_day(series, zone):
        day_type: DayType = calendar.day_type_for(day)
        label = day_type.label
        if label not in sums:
            sums[label] = Decimal(0)
            marks[label] = []
            order.append(label)
        sums[label] += window.billable_total().value
        marks[label].extend(window.qualities)
    totals = tuple(
        PeriodTotal(label, Quantity(sums[label], series.unit), QualityMix.of(marks[label]), len(marks[label]))
        for label in order
    )
    return TotalsByPeriod(totals, series.unit)


def peak_interval(series: IntervalSeries) -> PeakResult:
    """The largest billable interval in the series."""

    best_index = -1
    best_value = Decimal(0)
    for index, (value, quality) in enumerate(zip(series.values, series.qualities)):
        if not quality.billable:
            continue
        if best_index < 0 or value > best_value:
            best_index = index
            best_value = value
    if best_index < 0:
        return PeakResult(Decimal(0), None, -1, Quality.MISSING)
    return PeakResult(
        best_value,
        series.start + series.resolution * best_index,
        best_index,
        series.qualities[best_index],
    )


def rolling_sum(series: IntervalSeries, window_intervals: int) -> IntervalSeries:
    """A trailing rolling sum; the first ``window - 1`` intervals are missing."""

    if window_intervals <= 0:
        raise SeriesError("rolling window must be positive", window=window_intervals)
    values: list[Decimal] = []
    qualities: list[Quality] = []
    for index in range(series.count):
        if index + 1 < window_intervals:
            values.append(Decimal(0))
            qualities.append(Quality.MISSING)
            continue
        window_values = series.values[index + 1 - window_intervals : index + 1]
        window_marks = series.qualities[index + 1 - window_intervals : index + 1]
        worst = window_marks[0]
        for mark in window_marks[1:]:
            worst = worst.combine(mark)
        values.append(sum(window_values, Decimal(0)))
        qualities.append(worst)
    return series.with_values(values, qualities)


def rolling_demand(series: IntervalSeries, window_minutes: int) -> IntervalSeries:
    """Average power over a trailing window, in kW.

    Demand tariffs price the highest average power sustained over a window
    (fifteen, thirty or sixty minutes), not the highest instantaneous value.
    """

    if window_minutes % series.resolution_minutes:
        raise SeriesError(
            "demand window is not a whole number of intervals",
            window=window_minutes,
            resolution=series.resolution_minutes,
        )
    if not series.unit.is_energy:
        raise SeriesError("rolling demand needs an energy series", unit=series.unit.symbol)
    window_intervals = window_minutes // series.resolution_minutes
    summed = rolling_sum(series, window_intervals)
    hours = Decimal(window_minutes) / Decimal(60)
    return summed.with_values((value / hours for value in summed.values), summed.qualities).with_unit(Unit.KW)


def peak_demand(series: IntervalSeries, window_minutes: int) -> PeakResult:
    """The maximum rolling demand, stamped at the interval the window ends in."""

    return peak_interval(rolling_demand(series, window_minutes))


def load_factor(series: IntervalSeries, window_minutes: int | None = None) -> Decimal:
    """Average load divided by peak load, in ``[0, 1]`` for well-formed data."""

    if series.is_empty:
        return Decimal(0)
    window = window_minutes or series.resolution_minutes
    peak = peak_demand(series, window)
    if peak.value == 0:
        return Decimal(0)
    hours = series.hours_per_interval * series.count
    average = series.billable_total().value / hours
    return average / peak.value


def coincident_demand(series: IntervalSeries, instant: datetime, window_minutes: int) -> Decimal:
    """The site's rolling demand at the moment the system peaked."""

    demand = rolling_demand(series, window_minutes)
    if not demand.covers(instant):
        raise SeriesError(
            "the system peak is outside this series",
            instant=instant.isoformat(),
            start=demand.start.isoformat(),
            end=demand.end.isoformat(),
        )
    return demand.value_at(instant)
