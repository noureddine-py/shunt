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

from shunt.core.errors import SeriesError
from shunt.core.timeutil import TimeZoneSpec
from shunt.core.units import to_decimal
from shunt.engine.series.aggregate import group_by_day
from shunt.engine.series.frame import IntervalSeries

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
    """Every day examined, and the ones that were flagged.

    A report over fewer than ``minimum_days`` usable days flags nothing
    because nothing could be judged, which is not the same as finding
    nothing; :attr:`was_judged` tells the two apart.
    """

    anomalies: tuple[Anomaly, ...]
    centre: Decimal
    deviation: Decimal
    day_count: int
    threshold: Decimal
    minimum_days: int = 0

    @property
    def was_judged(self) -> bool:
        return self.day_count >= self.minimum_days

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
        if not self.was_judged:
            return (
                f"{self.day_count} whole days of complete data; at least {self.minimum_days} "
                "are needed to judge any of them"
            )
        if self.is_clean:
            return f"{self.day_count} days, nothing above {self.threshold} deviations"
        return f"{self.count} of {self.day_count} days flagged (median {self.centre})"


#: Scales the median absolute deviation to a standard deviation.
_MAD_SCALE = Decimal("0.6745")
#: Scales the mean absolute deviation to a standard deviation, for when the
#: median absolute deviation is zero (Iglewicz and Hoaglin's modified z-score).
_MEAN_DEVIATION_SCALE = Decimal("1.253314")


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

    The MAD is zero whenever at least half the days sit exactly on the
    median: a vacant property reading zero, or a flat contract load.  The
    score then falls back to ``|x - median| / (1.253314 * mean absolute
    deviation)``, which estimates the same standard deviation and keeps the
    threshold meaningful.  Only when every day is identical is nothing
    flagged, because nothing differs.
    """

    limit = to_decimal(threshold)
    days = _comparable_days(series, zone)
    if len(days) < minimum_days:
        return AnomalyReport((), Decimal(0), Decimal(0), len(days), limit, minimum_days)

    centre, deviation = median_absolute_deviation([rate for _, _, rate in days])
    if deviation != 0:
        factor, spread = _MAD_SCALE, deviation
    else:
        mean_deviation = sum((abs(rate - centre) for _, _, rate in days), Decimal(0)) / Decimal(len(days))
        if mean_deviation == 0:
            return AnomalyReport((), centre, deviation, len(days), limit, minimum_days)
        factor, spread = Decimal(1), _MEAN_DEVIATION_SCALE * mean_deviation

    anomalies: list[Anomaly] = []
    for day, total, rate in days:
        score = factor * abs(rate - centre) / spread
        if score > limit:
            anomalies.append(
                Anomaly(day=day, value=total, score=score, direction="high" if rate > centre else "low")
            )
    return AnomalyReport(tuple(anomalies), centre, deviation, len(days), limit, minimum_days)
