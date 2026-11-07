"""Calendar resolution for rating.

Rating needs to count how much of a date range fell in each period of a
calendar — which is what prorating a per-period standing charge across a
tariff change needs.  The calendars themselves, the library that holds them
and the flat default live in :mod:`shunt.domain.calendar`.

Minute counts here are wall-clock minutes.  On the two days a year that a
daylight transition lands inside a period, the wall clock and the elapsed time
disagree by an hour; consumption is unaffected because it is summed from the
intervals themselves, but a charge derived from period *duration* is not.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from shunt.core.errors import TariffError
from shunt.core.timeutil import iter_days
from shunt.domain.calendar import TouCalendar
from shunt.domain.enums import DayType

__all__ = ["period_minutes", "period_share", "day_type_counts", "CalendarUsage", "usage_table"]

def period_minutes(calendar: TouCalendar, start: date, end: date) -> dict[str, int]:
    """Wall-clock minutes in each period across ``[start, end)``."""

    if end < start:
        raise TariffError("range runs backwards", start=start.isoformat(), end=end.isoformat())
    totals: dict[str, int] = {}
    for day in iter_days(start, end):
        schedule = calendar.schedule_on(day)
        for period, minutes in schedule.minutes_by_period().items():
            totals[period] = totals.get(period, 0) + minutes
    return totals


def period_share(calendar: TouCalendar, start: date, end: date) -> dict[str, Decimal]:
    """Each period's share of the range, as fractions summing to one."""

    minutes = period_minutes(calendar, start, end)
    total = sum(minutes.values())
    if not total:
        return {}
    return {period: Decimal(value) / Decimal(total) for period, value in minutes.items()}


def day_type_counts(calendar: TouCalendar, start: date, end: date) -> dict[str, int]:
    """How many days of each kind fall in ``[start, end)``."""

    counts: dict[str, int] = {day_type.label: 0 for day_type in DayType}
    for day in iter_days(start, end):
        counts[calendar.day_type_for(day).label] += 1
    return counts


@dataclass(frozen=True, slots=True)
class CalendarUsage:
    """A period, its minutes and its share of a range."""

    period: str
    minutes: int
    share: Decimal

    @property
    def hours(self) -> Decimal:
        return Decimal(self.minutes) / Decimal(60)


def usage_table(calendar: TouCalendar, start: date, end: date) -> tuple[CalendarUsage, ...]:
    """The period breakdown of a range, ordered as the calendar names them."""

    minutes = period_minutes(calendar, start, end)
    shares: Mapping[str, Decimal] = period_share(calendar, start, end)
    ordered = [period for period in calendar.period_names if period in minutes]
    ordered.extend(period for period in minutes if period not in ordered)
    return tuple(
        CalendarUsage(period, minutes[period], shares.get(period, Decimal(0))) for period in ordered
    )
