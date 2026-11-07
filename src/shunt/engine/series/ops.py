"""Arithmetic over interval series.

Two series may only be combined where they overlap and where their grids
match, so every binary operation starts with :func:`align`.  Quality travels
with the arithmetic: the quality of a derived interval is the worst of the
inputs that produced it, which is what stops an estimated interval from
laundering itself into an actual total by being added to one.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import timedelta
from decimal import Decimal

from shunt.core.errors import SeriesError
from shunt.core.timeutil import floor_to
from shunt.core.units import Unit, to_decimal
from shunt.domain.quality import Quality

from .frame import IntervalSeries

__all__ = [
    "align",
    "combine",
    "add",
    "subtract",
    "maximum_of",
    "minimum_of",
    "scale",
    "negate",
    "clamp",
    "shift",
    "resample",
    "fill_from",
    "to_power",
    "to_energy",
    "sum_series",
]


def align(left: IntervalSeries, right: IntervalSeries) -> tuple[IntervalSeries, IntervalSeries]:
    """Clip both series to the span they share."""

    if left.resolution_minutes != right.resolution_minutes:
        raise SeriesError(
            "series resolutions differ",
            left=left.resolution_minutes,
            right=right.resolution_minutes,
        )
    start = max(left.start, right.start)
    end = min(left.end, right.end)
    if end <= start:
        empty_start = floor_to(start, left.resolution)
        return (
            IntervalSeries.empty(empty_start, left.resolution_minutes, left.unit, left.key),
            IntervalSeries.empty(empty_start, right.resolution_minutes, right.unit, right.key),
        )
    return left.slice_between(start, end), right.slice_between(start, end)


def combine(
    left: IntervalSeries,
    right: IntervalSeries,
    function: Callable[[Decimal, Decimal], object],
    unit: Unit | None = None,
) -> IntervalSeries:
    """Apply ``function`` element by element over the overlapping span."""

    if unit is None and left.unit is not right.unit:
        raise SeriesError(
            "cannot combine series of different units",
            left=left.unit.symbol,
            right=right.unit.symbol,
        )
    first, second = align(left, right)
    values = [to_decimal(function(a, b)) for a, b in zip(first.values, second.values)]
    qualities = [a.combine(b) for a, b in zip(first.qualities, second.qualities)]
    return IntervalSeries(
        first.start,
        first.resolution_minutes,
        tuple(values),
        tuple(qualities),
        unit or left.unit,
        left.key if left.key == right.key else None,
    )


def add(left: IntervalSeries, right: IntervalSeries) -> IntervalSeries:
    return combine(left, right, lambda a, b: a + b)


def subtract(left: IntervalSeries, right: IntervalSeries) -> IntervalSeries:
    return combine(left, right, lambda a, b: a - b)


def maximum_of(left: IntervalSeries, right: IntervalSeries) -> IntervalSeries:
    return combine(left, right, lambda a, b: a if a >= b else b)


def minimum_of(left: IntervalSeries, right: IntervalSeries) -> IntervalSeries:
    return combine(left, right, lambda a, b: a if a <= b else b)


def scale(series: IntervalSeries, factor: object) -> IntervalSeries:
    multiplier = to_decimal(factor)
    return series.with_values((value * multiplier for value in series.values), series.qualities)


def negate(series: IntervalSeries) -> IntervalSeries:
    return series.with_values((-value for value in series.values), series.qualities)


def clamp(
    series: IntervalSeries,
    lower: object | None = None,
    upper: object | None = None,
    quality: Quality | None = None,
) -> IntervalSeries:
    """Bound every value, optionally marking the ones that had to move."""

    low = to_decimal(lower) if lower is not None else None
    high = to_decimal(upper) if upper is not None else None
    if low is not None and high is not None and low > high:
        raise SeriesError("clamp bounds are inverted", lower=str(low), upper=str(high))
    values: list[Decimal] = []
    qualities: list[Quality] = []
    for value, existing in zip(series.values, series.qualities):
        bounded = value
        if low is not None and bounded < low:
            bounded = low
        if high is not None and bounded > high:
            bounded = high
        values.append(bounded)
        qualities.append(existing.combine(quality) if quality is not None and bounded != value else existing)
    return series.with_values(values, qualities)


def shift(series: IntervalSeries, intervals: int) -> IntervalSeries:
    """Move the whole series forward (positive) or back on the time axis."""

    return IntervalSeries(
        series.start + timedelta(minutes=series.resolution_minutes * intervals),
        series.resolution_minutes,
        series.values,
        series.qualities,
        series.unit,
        series.key,
    )


def resample(series: IntervalSeries, resolution_minutes: int, how: str = "sum") -> IntervalSeries:
    """Change the resolution of a series.

    ``how`` decides what a coarser interval means: ``"sum"`` for quantities
    that accumulate (energy), ``"mean"`` or ``"max"`` for quantities that do
    not (demand).  Going finer, a summed series is split evenly across the new
    intervals and an averaged one is repeated.
    """

    if how not in ("sum", "mean", "max"):
        raise SeriesError("unknown resampling rule", how=how)
    if resolution_minutes <= 0 or 1440 % resolution_minutes:
        raise SeriesError("resolution must divide a day evenly", resolution=resolution_minutes)
    if resolution_minutes == series.resolution_minutes:
        return series
    if series.is_empty:
        return IntervalSeries.empty(
            floor_to(series.start, timedelta(minutes=resolution_minutes)),
            resolution_minutes,
            series.unit,
            series.key,
        )

    if resolution_minutes > series.resolution_minutes:
        factor, remainder = divmod(resolution_minutes, series.resolution_minutes)
        if remainder:
            raise SeriesError(
                "target resolution is not a multiple of the source",
                source=series.resolution_minutes,
                target=resolution_minutes,
            )
        step = timedelta(minutes=resolution_minutes)
        if floor_to(series.start, step) != series.start:
            raise SeriesError(
                "series does not start on the coarser grid",
                start=series.start.isoformat(),
                target=resolution_minutes,
            )
        if series.count % factor:
            raise SeriesError(
                "series does not hold a whole number of coarse intervals",
                count=series.count,
                factor=factor,
            )
        values: list[Decimal] = []
        qualities: list[Quality] = []
        for index in range(0, series.count, factor):
            block = series.values[index : index + factor]
            marks = series.qualities[index : index + factor]
            if how == "sum":
                values.append(sum(block, Decimal(0)))
            elif how == "mean":
                values.append(sum(block, Decimal(0)) / Decimal(factor))
            else:
                values.append(max(block))
            worst = marks[0]
            for mark in marks[1:]:
                worst = worst.combine(mark)
            qualities.append(worst)
        return IntervalSeries(
            series.start,
            resolution_minutes,
            tuple(values),
            tuple(qualities),
            series.unit,
            series.key,
        )

    factor, remainder = divmod(series.resolution_minutes, resolution_minutes)
    if remainder:
        raise SeriesError(
            "source resolution is not a multiple of the target",
            source=series.resolution_minutes,
            target=resolution_minutes,
        )
    values = []
    qualities = []
    for value, quality in zip(series.values, series.qualities):
        share = value / Decimal(factor) if how == "sum" else value
        for _ in range(factor):
            values.append(share)
            qualities.append(quality)
    return IntervalSeries(
        series.start,
        resolution_minutes,
        tuple(values),
        tuple(qualities),
        series.unit,
        series.key,
    )


def fill_from(primary: IntervalSeries, secondary: IntervalSeries, quality: Quality = Quality.ESTIMATED) -> IntervalSeries:
    """Fill the unusable intervals of ``primary`` from ``secondary``.

    Only intervals that are missing or suspect are replaced, and the values
    taken from ``secondary`` are marked with ``quality`` — a substituted value
    is never actual, however good the source it came from was.
    """

    if primary.resolution_minutes != secondary.resolution_minutes:
        raise SeriesError("cannot fill across resolutions")
    values = list(primary.values)
    qualities = list(primary.qualities)
    for index, mark in enumerate(primary.qualities):
        if mark.billable:
            continue
        instant = primary.start + primary.resolution * index
        if not secondary.covers(instant):
            continue
        source_quality = secondary.quality_at(instant)
        if not source_quality.billable:
            continue
        values[index] = secondary.value_at(instant)
        qualities[index] = quality.combine(source_quality)
    return primary.with_values(values, qualities)


def to_power(series: IntervalSeries) -> IntervalSeries:
    """Convert an energy series into the average power over each interval."""

    if not series.unit.is_energy:
        raise SeriesError("series is not energy", unit=series.unit.symbol)
    hours = series.hours_per_interval
    converted = series.with_values((value / hours for value in series.values), series.qualities)
    return converted.with_unit(Unit.KW)


def to_energy(series: IntervalSeries) -> IntervalSeries:
    """Convert an average-power series into energy per interval."""

    if not series.unit.is_power:
        raise SeriesError("series is not power", unit=series.unit.symbol)
    hours = series.hours_per_interval
    converted = series.with_values((value * hours for value in series.values), series.qualities)
    return converted.with_unit(Unit.KWH)


def sum_series(parts: Iterable[IntervalSeries]) -> IntervalSeries:
    """Add any number of series together over the span they all share."""

    total: IntervalSeries | None = None
    for part in parts:
        total = part if total is None else add(total, part)
    if total is None:
        raise SeriesError("cannot sum an empty collection of series")
    return total
