"""Quality summaries over a series.

:mod:`shunt.domain.quality` defines what a single flag means; this module says
what a whole series of them amounts to — how much was measured, where the
holes are, and whether the run is good enough to bill.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from decimal import Decimal

from shunt.core.errors import SeriesError
from shunt.domain.quality import Quality, QualityMix

from .frame import Interval, IntervalSeries
from .gaps import Gap, find_gaps, longest_gap

__all__ = [
    "QualityReport",
    "summarise",
    "mark_where",
    "downgrade",
    "mask",
    "billable_fraction",
    "require_billable",
    "estimated_share",
]


@dataclass(frozen=True, slots=True)
class QualityReport:
    """Everything an operator needs to decide whether a series can be billed."""

    interval_count: int
    mix: QualityMix
    gaps: tuple[Gap, ...]
    worst: Quality

    @property
    def gap_count(self) -> int:
        return len(self.gaps)

    @property
    def longest_gap_intervals(self) -> int:
        return max((gap.length for gap in self.gaps), default=0)

    @property
    def missing_intervals(self) -> int:
        return sum(gap.length for gap in self.gaps)

    @property
    def is_complete(self) -> bool:
        return self.mix.is_complete

    @property
    def coverage(self) -> float:
        if not self.interval_count:
            return 0.0
        return (self.interval_count - self.missing_intervals) / self.interval_count

    def describe(self) -> str:
        if not self.interval_count:
            return "empty series"
        return (
            f"{self.interval_count} intervals, {self.mix.describe()}, "
            f"{self.gap_count} gaps, longest {self.longest_gap_intervals}"
        )


def summarise(series: IntervalSeries) -> QualityReport:
    """Build a :class:`QualityReport` for ``series``."""

    unusable = (Quality.MISSING, Quality.SUSPECT)
    return QualityReport(
        interval_count=series.count,
        mix=series.quality_mix(),
        gaps=find_gaps(series, unusable),
        worst=series.worst_quality(),
    )


def mark_where(
    series: IntervalSeries,
    predicate: Callable[[Interval], bool],
    quality: Quality,
) -> IntervalSeries:
    """Downgrade the quality of every interval matching ``predicate``."""

    qualities = [
        existing.combine(quality) if predicate(interval) else existing
        for interval, existing in zip(series.intervals(), series.qualities)
    ]
    return series.with_values(series.values, qualities)


def downgrade(series: IntervalSeries, quality: Quality) -> IntervalSeries:
    """Apply ``quality`` as a floor to the whole series."""

    return series.with_values(series.values, [existing.combine(quality) for existing in series.qualities])


def mask(series: IntervalSeries, qualities: Iterable[Quality]) -> tuple[bool, ...]:
    """A boolean mask of the intervals whose quality is in ``qualities``."""

    wanted = set(qualities)
    return tuple(quality in wanted for quality in series.qualities)


def billable_fraction(series: IntervalSeries) -> Decimal:
    if series.is_empty:
        return Decimal(0)
    billable = sum(1 for quality in series.qualities if quality.billable)
    return Decimal(billable) / Decimal(series.count)


def estimated_share(series: IntervalSeries) -> Decimal:
    """The share of billable energy that was estimated rather than measured."""

    total = series.billable_total().value
    if total == 0:
        return Decimal(0)
    estimated = sum(
        (value for value, quality in zip(series.values, series.qualities) if quality.is_derived),
        Decimal(0),
    )
    return estimated / total


def require_billable(series: IntervalSeries, allow_estimated: bool = True) -> None:
    """Raise unless every interval can go on a bill."""

    report = summarise(series)
    if report.gaps:
        gap = longest_gap(series, (Quality.MISSING, Quality.SUSPECT))
        raise SeriesError(
            "series has intervals that cannot be billed",
            gaps=report.gap_count,
            longest=gap.describe() if gap else None,
        )
    if not allow_estimated and any(quality.is_derived for quality in series.qualities):
        raise SeriesError("series contains estimated data and the caller asked for measured only")
