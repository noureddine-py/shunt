"""Estimation: filling the intervals that validation refused.

Every estimate is a guess, so the engine records which method produced each
one and marks the interval :data:`Quality.ESTIMATED`.  Two rules are absolute:
an estimate never overwrites a billable interval, and a gap longer than the
policy's limit is left alone rather than invented — a month of missing data is
an operational problem, not an arithmetic one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum

from ..errors import DataError
from ..model.quality import Quality
from ..series.frame import IntervalSeries
from ..series.gaps import Gap, find_gaps
from ..units import to_decimal

__all__ = [
    "EstimationMethod",
    "EstimationPolicy",
    "FilledGap",
    "EstimationResult",
    "estimate",
]

_UNUSABLE = (Quality.MISSING, Quality.SUSPECT)


class EstimationMethod(Enum):
    """How a gap is filled."""

    NONE = ("none", ("skip",))
    ZERO = ("zero", ("zeroes",))
    LINEAR = ("linear", ("interpolate", "interpolation"))
    PREVIOUS_DAY = ("previous_day", ("same_time_yesterday", "shift"))
    PROFILE = ("profile", ("historic", "day_profile"))

    def __init__(self, label: str, aliases: tuple[str, ...]) -> None:
        self.label = label
        self.aliases = aliases

    @classmethod
    def parse(cls, text: str) -> "EstimationMethod":
        wanted = str(text).strip().lower().replace("-", "_")
        for member in cls:
            if member.label == wanted or wanted in member.aliases:
                return member
        raise DataError("unknown estimation method", value=text)

    @property
    def needs_history(self) -> bool:
        return self is EstimationMethod.PROFILE


@dataclass(frozen=True, slots=True)
class EstimationPolicy:
    """What may be estimated, how, and how far."""

    method: EstimationMethod = EstimationMethod.LINEAR
    max_gap_intervals: int = 96
    fallback: EstimationMethod = EstimationMethod.PREVIOUS_DAY
    #: Whether a gap at the very start or end of a series may be filled.
    allow_edges: bool = False

    def __post_init__(self) -> None:
        if self.max_gap_intervals < 0:
            raise DataError("max gap must not be negative", value=self.max_gap_intervals)

    def permits(self, gap: Gap, series: IntervalSeries) -> bool:
        if gap.length > self.max_gap_intervals:
            return False
        if self.allow_edges:
            return True
        return gap.start_index > 0 and gap.end_index < series.count


@dataclass(frozen=True, slots=True)
class FilledGap:
    """One gap that was filled, and how."""

    gap: Gap
    method: EstimationMethod
    intervals: int
    energy: Decimal

    def describe(self) -> str:
        return f"{self.intervals} intervals from {self.gap.start.isoformat()} by {self.method.label}"


@dataclass(frozen=True, slots=True)
class EstimationResult:
    """The estimated series and an account of what was done to it."""

    series: IntervalSeries
    filled: tuple[FilledGap, ...] = field(default_factory=tuple)
    skipped: tuple[Gap, ...] = field(default_factory=tuple)

    @property
    def filled_intervals(self) -> int:
        return sum(item.intervals for item in self.filled)

    @property
    def skipped_intervals(self) -> int:
        return sum(gap.length for gap in self.skipped)

    @property
    def is_complete(self) -> bool:
        return not self.skipped and self.series.is_complete()

    def describe(self) -> str:
        if not self.filled and not self.skipped:
            return "nothing to estimate"
        parts = [f"filled {self.filled_intervals} intervals"]
        if self.skipped:
            parts.append(f"left {self.skipped_intervals} intervals unestimated")
        return ", ".join(parts)


def _neighbour_before(values: list[Decimal], qualities: list[Quality], index: int) -> Decimal | None:
    for position in range(index - 1, -1, -1):
        if qualities[position].billable:
            return values[position]
    return None


def _neighbour_after(values: list[Decimal], qualities: list[Quality], index: int) -> Decimal | None:
    for position in range(index + 1, len(values)):
        if qualities[position].billable:
            return values[position]
    return None


def _linear_fill(values: list[Decimal], qualities: list[Quality], gap: Gap) -> list[Decimal] | None:
    before = _neighbour_before(values, qualities, gap.start_index)
    after = _neighbour_after(values, qualities, gap.end_index - 1)
    if before is None or after is None:
        return None
    steps = Decimal(gap.length + 1)
    return [before + (after - before) * Decimal(step) / steps for step in range(1, gap.length + 1)]


def _previous_day_fill(
    values: list[Decimal],
    qualities: list[Quality],
    gap: Gap,
    intervals_per_day: int,
) -> list[Decimal] | None:
    filled: list[Decimal] = []
    for index in range(gap.start_index, gap.end_index):
        source = index - intervals_per_day
        if source < 0 or not qualities[source].billable:
            return None
        filled.append(values[source])
    return filled


def _profile_fill(
    gap: Gap,
    series: IntervalSeries,
    history: IntervalSeries,
    intervals_per_day: int,
) -> list[Decimal] | None:
    """Average the same time of day across every whole day of ``history``."""

    if history.resolution_minutes != series.resolution_minutes:
        raise DataError("history resolution does not match the series")
    days = history.count // intervals_per_day
    if days < 1:
        return None
    filled: list[Decimal] = []
    for index in range(gap.start_index, gap.end_index):
        slot = (index + _offset_slots(series, history, intervals_per_day)) % intervals_per_day
        samples = [
            history.values[day * intervals_per_day + slot]
            for day in range(days)
            if history.qualities[day * intervals_per_day + slot].billable
        ]
        if not samples:
            return None
        filled.append(sum(samples, Decimal(0)) / Decimal(len(samples)))
    return filled


def _offset_slots(series: IntervalSeries, history: IntervalSeries, intervals_per_day: int) -> int:
    """How far the series start is from the history start, in slots."""

    delta = series.start - history.start
    slots = int(delta.total_seconds() // (series.resolution_minutes * 60))
    return slots % intervals_per_day


def estimate(
    series: IntervalSeries,
    policy: EstimationPolicy | None = None,
    history: IntervalSeries | None = None,
) -> EstimationResult:
    """Fill the unusable intervals of ``series`` according to ``policy``."""

    settings = policy or EstimationPolicy()
    if settings.method is EstimationMethod.NONE:
        return EstimationResult(series, (), find_gaps(series, _UNUSABLE))

    values = list(series.values)
    qualities = list(series.qualities)
    intervals_per_day = 1440 // series.resolution_minutes
    filled: list[FilledGap] = []
    skipped: list[Gap] = []

    for gap in find_gaps(series, _UNUSABLE):
        if not settings.permits(gap, series):
            skipped.append(gap)
            continue
        for method in (settings.method, settings.fallback):
            if method is EstimationMethod.NONE:
                continue
            if method is EstimationMethod.PROFILE and history is None:
                continue
            replacement = _apply_method(method, values, qualities, gap, series, history, intervals_per_day)
            if replacement is None:
                continue
            for offset, value in enumerate(replacement):
                values[gap.start_index + offset] = value
                qualities[gap.start_index + offset] = Quality.ESTIMATED
            filled.append(FilledGap(gap, method, gap.length, sum(replacement, Decimal(0))))
            break
        else:
            skipped.append(gap)

    return EstimationResult(series.with_values(values, qualities), tuple(filled), tuple(skipped))


def _apply_method(
    method: EstimationMethod,
    values: list[Decimal],
    qualities: list[Quality],
    gap: Gap,
    series: IntervalSeries,
    history: IntervalSeries | None,
    intervals_per_day: int,
) -> list[Decimal] | None:
    if method is EstimationMethod.ZERO:
        return [Decimal(0)] * gap.length
    if method is EstimationMethod.LINEAR:
        return _linear_fill(values, qualities, gap)
    if method is EstimationMethod.PREVIOUS_DAY:
        return _previous_day_fill(values, qualities, gap, intervals_per_day)
    if method is EstimationMethod.PROFILE and history is not None:
        return _profile_fill(gap, series, history, intervals_per_day)
    return None


def estimated_energy(result: EstimationResult) -> Decimal:
    """The total energy the estimator invented, for reporting."""

    return sum((item.energy for item in result.filled), to_decimal(0))
