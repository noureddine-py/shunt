"""Finding and describing the holes in a series."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from shunt.domain.quality import Quality

from .frame import IntervalSeries

__all__ = ["Gap", "find_gaps", "longest_gap", "gap_minutes", "coverage_ratio", "has_gap_longer_than"]


@dataclass(frozen=True, slots=True)
class Gap:
    """A run of consecutive intervals that cannot be billed."""

    start_index: int
    length: int
    start: datetime
    resolution_minutes: int
    quality: Quality = Quality.MISSING

    @property
    def end_index(self) -> int:
        """The index one past the end of the gap."""

        return self.start_index + self.length

    @property
    def end(self) -> datetime:
        return self.start + timedelta(minutes=self.resolution_minutes * self.length)

    @property
    def minutes(self) -> int:
        return self.resolution_minutes * self.length

    @property
    def hours(self) -> float:
        return self.minutes / 60

    def contains_index(self, index: int) -> bool:
        return self.start_index <= index < self.end_index

    def describe(self) -> str:
        return f"{self.length} intervals ({self.minutes} min) from {self.start.isoformat()} [{self.quality.label}]"


def find_gaps(
    series: IntervalSeries,
    qualities: Iterable[Quality] = (Quality.MISSING,),
) -> tuple[Gap, ...]:
    """Every maximal run of intervals whose quality is in ``qualities``."""

    wanted = set(qualities)
    gaps: list[Gap] = []
    run_start: int | None = None
    run_quality = Quality.MISSING
    for index, quality in enumerate(series.qualities):
        if quality in wanted:
            if run_start is None:
                run_start = index
                run_quality = quality
            else:
                run_quality = run_quality.combine(quality)
            continue
        if run_start is not None:
            gaps.append(
                Gap(
                    run_start,
                    index - run_start,
                    series.start + series.resolution * run_start,
                    series.resolution_minutes,
                    run_quality,
                )
            )
            run_start = None
    if run_start is not None:
        gaps.append(
            Gap(
                run_start,
                series.count - run_start,
                series.start + series.resolution * run_start,
                series.resolution_minutes,
                run_quality,
            )
        )
    return tuple(gaps)


def longest_gap(series: IntervalSeries, qualities: Iterable[Quality] = (Quality.MISSING,)) -> Gap | None:
    gaps = find_gaps(series, qualities)
    if not gaps:
        return None
    return max(gaps, key=lambda gap: (gap.length, -gap.start_index))


def gap_minutes(series: IntervalSeries, qualities: Iterable[Quality] = (Quality.MISSING,)) -> int:
    return sum(gap.minutes for gap in find_gaps(series, qualities))


def has_gap_longer_than(series: IntervalSeries, intervals: int) -> bool:
    gap = longest_gap(series)
    return gap is not None and gap.length > intervals


def coverage_ratio(series: IntervalSeries) -> float:
    """The share of intervals that are billable, in ``[0, 1]``."""

    if series.is_empty:
        return 0.0
    billable = sum(1 for quality in series.qualities if quality.billable)
    return billable / series.count
