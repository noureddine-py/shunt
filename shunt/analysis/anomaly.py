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
from ..series.aggregate import PeriodTotal, daily_totals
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


def find_anomalies(
    series: IntervalSeries,
    zone: TimeZoneSpec,
    threshold: object = "3.5",
    minimum_days: int = 7,
) -> AnomalyReport:
    """Flag the daily totals that sit far from the median day.

    The score is the scaled deviation ``0.6745 * |x - median| / MAD``, which
    is the conventional normalisation that makes the threshold comparable to a
    number of standard deviations for well-behaved data.
    """

    limit = to_decimal(threshold)
    totals: list[PeriodTotal] = daily_totals(series, zone)
    complete = [total for total in totals if total.mix.is_complete]
    if len(complete) < minimum_days:
        return AnomalyReport((), Decimal(0), Decimal(0), len(complete), limit)

    values = [total.quantity.value for total in complete]
    centre, deviation = median_absolute_deviation(values)
    if deviation == 0:
        # Every day sits on the median, so any day that does not is an outlier
        # by definition and the scaled score would divide by zero.
        flagged = tuple(
            Anomaly(
                day=date.fromisoformat(total.label),
                value=total.quantity.value,
                score=_CERTAIN,
                direction="high" if total.quantity.value > centre else "low",
            )
            for total in complete
            if total.quantity.value != centre
        )
        return AnomalyReport(flagged, centre, deviation, len(complete), limit)

    scale = Decimal("0.6745")
    anomalies: list[Anomaly] = []
    for total in complete:
        value = total.quantity.value
        score = scale * abs(value - centre) / deviation
        if score > limit:
            anomalies.append(
                Anomaly(
                    day=date.fromisoformat(total.label),
                    value=value,
                    score=score,
                    direction="high" if value > centre else "low",
                )
            )
    return AnomalyReport(tuple(anomalies), centre, deviation, len(complete), limit)
