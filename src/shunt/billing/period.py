"""Billing periods.

A period is a half-open range of local dates: ``start_on`` is the first day
billed and ``end_on`` is the day the next period starts.  Every length in the
engine — days billed, proration factors, the span handed to the rating engine
— is derived from that one convention, so the boundary day is never counted
twice.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta

from shunt.core.errors import BillingError
from shunt.core.timeutil import add_months, days_between
from shunt.domain.account import BillingCycle
from shunt.domain.enums import CycleKind

__all__ = ["BillingPeriod", "period_containing", "periods_between", "generate_periods"]


@dataclass(frozen=True, slots=True)
class BillingPeriod:
    """A half-open range of local days, with the cycle that produced it."""

    start_on: date
    end_on: date
    cycle_code: str = ""
    sequence: int = 0

    def __post_init__(self) -> None:
        if self.end_on <= self.start_on:
            raise BillingError(
                "billing period is empty",
                start_on=self.start_on.isoformat(),
                end_on=self.end_on.isoformat(),
            )

    @property
    def days(self) -> int:
        return days_between(self.start_on, self.end_on)

    @property
    def last_day(self) -> date:
        return self.end_on - timedelta(days=1)

    @property
    def label(self) -> str:
        return f"{self.start_on.isoformat()}..{self.end_on.isoformat()}"

    def contains(self, day: date) -> bool:
        return self.start_on <= day < self.end_on

    def overlaps(self, other: BillingPeriod) -> bool:
        return self.start_on < other.end_on and other.start_on < self.end_on

    def clipped_to(self, start: date, end: date) -> BillingPeriod | None:
        lower = max(self.start_on, start)
        upper = min(self.end_on, end)
        if upper <= lower:
            return None
        return BillingPeriod(lower, upper, self.cycle_code, self.sequence)

    def days_in_common(self, start: date, end: date) -> int:
        lower = max(self.start_on, start)
        upper = min(self.end_on, end)
        return max(0, days_between(lower, upper))

    def describe(self) -> str:
        return f"{self.label} ({self.days} days)"


def _next_boundary(cycle: BillingCycle, start: date) -> date:
    if cycle.kind is CycleKind.FIXED_DAYS:
        return start + timedelta(days=cycle.length_days)
    return add_months(start, cycle.months_per_period)


def _anchor_on_or_before(cycle: BillingCycle, day: date) -> date:
    """The most recent cycle boundary at or before ``day``."""

    if cycle.kind is CycleKind.FIXED_DAYS:
        raise BillingError(
            "a fixed-day cycle has no calendar anchor; generate from a known start",
            cycle=cycle.code,
        )
    candidate = date(day.year, day.month, min(cycle.anchor_day, 28))
    if candidate > day:
        candidate = add_months(candidate, -1)
    if cycle.months_per_period > 1:
        offset = (candidate.month - 1) % cycle.months_per_period
        if offset:
            candidate = add_months(candidate, -offset)
    return candidate


def period_containing(cycle: BillingCycle, day: date, sequence: int = 0) -> BillingPeriod:
    """The period of ``cycle`` that ``day`` falls in."""

    start = _anchor_on_or_before(cycle, day)
    return BillingPeriod(start, _next_boundary(cycle, start), cycle.code, sequence)


def generate_periods(cycle: BillingCycle, start: date, count: int) -> tuple[BillingPeriod, ...]:
    """``count`` consecutive periods beginning at ``start``."""

    if count <= 0:
        raise BillingError("period count must be positive", count=count)
    periods: list[BillingPeriod] = []
    cursor = start
    for sequence in range(1, count + 1):
        boundary = _next_boundary(cycle, cursor)
        periods.append(BillingPeriod(cursor, boundary, cycle.code, sequence))
        cursor = boundary
    return tuple(periods)


def periods_between(cycle: BillingCycle, start: date, end: date) -> tuple[BillingPeriod, ...]:
    """Every period of ``cycle`` that overlaps ``[start, end)``."""

    if end <= start:
        raise BillingError("range runs backwards or is empty")
    if cycle.kind is CycleKind.FIXED_DAYS:
        cursor = start
    else:
        cursor = _anchor_on_or_before(cycle, start)
    periods: list[BillingPeriod] = []
    sequence = 1
    while cursor < end:
        boundary = _next_boundary(cycle, cursor)
        periods.append(BillingPeriod(cursor, boundary, cycle.code, sequence))
        cursor = boundary
        sequence += 1
    return tuple(periods)


def iter_days_of(period: BillingPeriod) -> Iterator[date]:
    cursor = period.start_on
    while cursor < period.end_on:
        yield cursor
        cursor += timedelta(days=1)
