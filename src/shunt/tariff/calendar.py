"""Calendar resolution for rating.

The tariff layer needs three things from a calendar that the calendar itself
does not provide: a place to look one up by code, a default for tariffs that
have no time-of-use structure at all, and the ability to count how much of a
date range fell in each period — which is what prorating a per-period standing
charge across a tariff change needs.

Minute counts here are wall-clock minutes.  On the two days a year that a
daylight transition lands inside a period, the wall clock and the elapsed time
disagree by an hour; consumption is unaffected because it is summed from the
intervals themselves, but a charge derived from period *duration* is not.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from shunt.core.errors import TariffError
from shunt.core.registry import Registry
from shunt.core.timeutil import iter_days
from shunt.model.calendarspec import DaySchedule, Season, TouCalendar, TouWindow
from shunt.model.enums import DayType, PeriodKind

__all__ = [
    "CalendarLibrary",
    "flat_calendar",
    "period_minutes",
    "period_share",
    "day_type_counts",
    "FLAT_PERIOD",
]

#: The period name a tariff without time-of-use structure bills everything in.
FLAT_PERIOD = "ALL"


def flat_calendar(code: str = "FLAT", period: str = FLAT_PERIOD) -> TouCalendar:
    """A calendar with one season, one day type and one all-day period."""

    window = TouWindow(period, PeriodKind.OFF_PEAK, 0, 1440)
    season = Season("ALLYEAR", 1, 1, 12, 31)
    return TouCalendar(
        code=code,
        name="flat",
        seasons=(season,),
        schedules=(DaySchedule("ALLYEAR", DayType.WEEKDAY, (window,)),),
    )


class CalendarLibrary:
    """The calendars a deployment knows, addressed by code."""

    __slots__ = ("_calendars", "_default")

    def __init__(self, calendars: Iterable[TouCalendar] = (), default: TouCalendar | None = None) -> None:
        self._calendars: Registry[str, TouCalendar] = Registry("calendar")
        for calendar in calendars:
            self._calendars.add(calendar.code, calendar)
        self._default = default or flat_calendar()

    def add(self, calendar: TouCalendar, replace: bool = False) -> TouCalendar:
        return self._calendars.add(calendar.code, calendar, replace=replace)

    def require(self, code: str) -> TouCalendar:
        return self._calendars.require(code.strip().upper())

    def get(self, code: str | None) -> TouCalendar:
        """The named calendar, or the flat default when ``code`` is ``None``."""

        if code is None:
            return self._default
        return self.require(code)

    @property
    def default(self) -> TouCalendar:
        return self._default

    @property
    def codes(self) -> tuple[str, ...]:
        return self._calendars.keys()

    def __contains__(self, code: object) -> bool:
        return isinstance(code, str) and code.strip().upper() in self._calendars

    def __len__(self) -> int:
        return len(self._calendars)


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
