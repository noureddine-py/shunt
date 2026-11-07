"""Finding days that do not look like the others.

The engine uses the median absolute deviation rather than the standard
deviation: consumption data has outliers by definition — that is what is being
looked for — and a mean-based measure lets one bad day hide the next one.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from ..errors import SeriesError
from ..series.aggregate import group_by_day
from ..series.frame import IntervalSeries
from ..timeutil import TimeZoneSpec
from ..units import to_decimal

__all__ = ["Anomaly", "AnomalyReport", "median", "median_absolute_deviation", "find_anomalies"]


def median(values: Sequence[Decimal]) -> Decimal:
    """The middle value, averaging the two middles for an even count."""

    if not values:
        raise SeriesError("cannot take the median of nothing")
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / Decimal(2)


def median_absolute_deviation(values: Sequence[Decimal]) -> tuple[Decimal, Decimal]:
    """The median and the median of the absolute deviations from it."""

    centre = median(values)
    return centre, median([abs(value - centre) for value in values])


@dataclass(frozen=True, slots=True)
class Anomaly:
    """One day that stands out, and by how much."""

    day: date
    value: Decimal
    score: Decimal
    direction: str

    @property
    def is_high(self) -> bool:
        return self.direction == "high"

    def describe(self) -> str:
        return f"{self.day.isoformat()}: {self.value} ({self.direction}, score {self.score.quantize(Decimal('0.01'))})"


@dataclass(frozen=True, slots=True)
class AnomalyReport:
    """Every day examined, and the ones that were flagged."""

    anomalies: tuple[Anomaly, ...]
    centre: Decimal
    deviation: Decimal
    day_count: int
    threshold: Decimal

    @property
    def count(self) -> int:
        return len(self.anomalies)

    @property
    def high(self) -> tuple[Anomaly, ...]:
        return tuple(item for item in self.anomalies if item.is_high)

    @property
    def low(self) -> tuple[Anomaly, ...]:
        return tuple(item for item in self.anomalies if not item.is_high)

    @property
    def is_clean(self) -> bool:
        return not self.anomalies

    def describe(self) -> str:
        if self.is_clean:
            return f"{self.day_count} days, nothing above {self.threshold} deviations"
        return f"{self.count} of {self.day_count} days flagged (median {self.centre})"


#: The score given when the deviation is zero and any difference is decisive.
_CERTAIN = Decimal("999")


_HOURS_PER_DAY = Decimal(24)


def _comparable_days(series: IntervalSeries, zone: TimeZoneSpec) -> list[tuple[date, Decimal, Decimal]]:
    """Every whole, complete local day: its total, and that total per 24 hours.

    A day only partly inside the series (the first and last local days of a
    UTC-aligned series, say) is not comparable with the others at all, and is
    left out.  The two daylight-transition days are whole but 23 and 25 hours
    long, so they are compared on a 24-hour footing; otherwise a flat
    three-shift load flags the short day as low and the long day as high
    every year.
    """

    days: list[tuple[date, Decimal, Decimal]] = []
    step = int(series.resolution.total_seconds())
    for day, window in group_by_day(series, zone):
        length = int(zone.day_length(day).total_seconds())
        if window.count * step != length or not window.is_complete():
            continue
        total = window.billable_total().value
        days.append((day, total, total * _HOURS_PER_DAY * 3600 / Decimal(length)))
    return days


def find_anomalies(
    series: IntervalSeries,
    zone: TimeZoneSpec,
    threshold: object = "3.5",
    minimum_days: int = 7,
) -> AnomalyReport:
    """Flag the whole days whose consumption sits far from the median day.

    The score is the scaled deviation ``0.6745 * |x - median| / MAD``, which
    is the conventional normalisation that makes the threshold comparable to a
    number of standard deviations for well-behaved data.  Days are compared
    by consumption per 24 hours (see :func:`_comparable_days`); an anomaly
    reports the day's actual total.
    """

    limit = to_decimal(threshold)
    days = _comparable_days(series, zone)
    if len(days) < minimum_days:
        return AnomalyReport((), Decimal(0), Decimal(0), len(days), limit)

    centre, deviation = median_absolute_deviation([rate for _, _, rate in days])
    if deviation == 0:
        # Every day sits on the median, so any day that does not is an outlier
        # by definition and the scaled score would divide by zero.
        flagged = tuple(
            Anomaly(day=day, value=total, score=_CERTAIN, direction="high" if rate > centre else "low")
            for day, total, rate in days
            if rate != centre
        )
        return AnomalyReport(flagged, centre, deviation, len(days), limit)

    scale = Decimal("0.6745")
    anomalies: list[Anomaly] = []
    for day, total, rate in days:
        score = scale * abs(rate - centre) / deviation
        if score > limit:
            anomalies.append(
                Anomaly(day=day, value=total, score=score, direction="high" if rate > centre else "low")
            )
    return AnomalyReport(tuple(anomalies), centre, deviation, len(days), limit)
