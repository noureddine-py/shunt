"""Time-of-use calendars.

A calendar answers one question: given a local wall time, which named period
is the meter in?  Getting there takes three lookups — which season the date
falls in, what kind of day it is, and which window of that day's schedule
contains the time.

Windows are half-open on the minute-of-day axis and must tile the whole day,
so every minute of every day maps to exactly one period.  A window may wrap
midnight (``start_minute > end_minute``); the night rate normally does.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime

from shunt.core.errors import TariffError
from shunt.core.identity import normalise_id
from shunt.core.registry import Registry

from .enums import DayType, PeriodKind

__all__ = [
    "Season",
    "TouWindow",
    "DaySchedule",
    "TouCalendar",
    "CalendarLibrary",
    "flat_calendar",
    "FLAT_PERIOD",
    "MINUTES_PER_DAY",
]

MINUTES_PER_DAY = 1440


@dataclass(frozen=True, slots=True)
class Season:
    """A named range of the year, inclusive at both ends and able to wrap."""

    name: str
    start_month: int
    start_day: int
    end_month: int
    end_day: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", normalise_id(self.name, "season name"))
        for month, day in ((self.start_month, self.start_day), (self.end_month, self.end_day)):
            if not 1 <= month <= 12:
                raise TariffError("season month out of range", season=self.name, month=month)
            if not 1 <= day <= 31:
                raise TariffError("season day out of range", season=self.name, day=day)

    @property
    def wraps_year_end(self) -> bool:
        return (self.start_month, self.start_day) > (self.end_month, self.end_day)

    def contains(self, day: date) -> bool:
        point = (day.month, day.day)
        start = (self.start_month, self.start_day)
        end = (self.end_month, self.end_day)
        if self.wraps_year_end:
            return point >= start or point <= end
        return start <= point <= end

    def describe(self) -> str:
        return f"{self.name} {self.start_month:02d}-{self.start_day:02d}..{self.end_month:02d}-{self.end_day:02d}"


@dataclass(frozen=True, slots=True)
class TouWindow:
    """A named span of the clock, half-open, possibly wrapping midnight."""

    period: str
    kind: PeriodKind
    start_minute: int
    end_minute: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "period", normalise_id(self.period, "period name"))
        for value in (self.start_minute, self.end_minute):
            if not 0 <= value <= MINUTES_PER_DAY:
                raise TariffError("window minute out of range", period=self.period, minute=value)
        if self.start_minute == self.end_minute:
            raise TariffError("window is empty", period=self.period, minute=self.start_minute)

    @property
    def wraps_midnight(self) -> bool:
        return self.end_minute < self.start_minute

    @property
    def length_minutes(self) -> int:
        if self.wraps_midnight:
            return MINUTES_PER_DAY - self.start_minute + self.end_minute
        return self.end_minute - self.start_minute

    def contains(self, minute: int) -> bool:
        if not 0 <= minute < MINUTES_PER_DAY:
            raise TariffError("minute of day out of range", minute=minute)
        if self.wraps_midnight:
            return minute >= self.start_minute or minute < self.end_minute
        return self.start_minute <= minute < self.end_minute

    def spans(self) -> tuple[tuple[int, int], ...]:
        """The window as one or two non-wrapping ``[start, end)`` spans."""

        if not self.wraps_midnight:
            return ((self.start_minute, self.end_minute),)
        return ((self.start_minute, MINUTES_PER_DAY), (0, self.end_minute))

    def describe(self) -> str:
        return f"{self.period} {_clock(self.start_minute)}-{_clock(self.end_minute)}"


def _clock(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"


@dataclass(frozen=True, slots=True)
class DaySchedule:
    """The windows that apply to one season and one kind of day."""

    season: str
    day_type: DayType
    windows: tuple[TouWindow, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "season", normalise_id(self.season, "season name"))
        if not self.windows:
            raise TariffError("day schedule has no windows", season=self.season)
        self._check_tiling()

    def _check_tiling(self) -> None:
        covered = [0] * MINUTES_PER_DAY
        for window in self.windows:
            for start, end in window.spans():
                for minute in range(start, end):
                    covered[minute] += 1
        overlapping = covered.count(2) + sum(1 for c in covered if c > 2)
        if overlapping:
            raise TariffError(
                "windows overlap",
                season=self.season,
                day_type=self.day_type.label,
                minutes=overlapping,
            )
        missing = covered.count(0)
        if missing:
            raise TariffError(
                "windows do not cover the whole day",
                season=self.season,
                day_type=self.day_type.label,
                minutes=missing,
            )

    def window_at(self, minute: int) -> TouWindow:
        for window in self.windows:
            if window.contains(minute):
                return window
        raise TariffError("no window covers this minute", season=self.season, minute=minute)

    def minutes_by_period(self) -> dict[str, int]:
        totals: dict[str, int] = {}
        for window in self.windows:
            totals[window.period] = totals.get(window.period, 0) + window.length_minutes
        return totals

    @property
    def periods(self) -> tuple[str, ...]:
        seen: list[str] = []
        for window in self.windows:
            if window.period not in seen:
                seen.append(window.period)
        return tuple(seen)


@dataclass(frozen=True, slots=True)
class TouCalendar:
    """Seasons, day types and schedules, addressed by code."""

    code: str
    name: str = ""
    seasons: tuple[Season, ...] = field(default_factory=tuple)
    schedules: tuple[DaySchedule, ...] = field(default_factory=tuple)
    holidays: frozenset[date] = field(default_factory=frozenset)
    #: Day types that fall back to the weekday schedule when none is defined.
    fallback_day_type: DayType = DayType.WEEKDAY

    def __post_init__(self) -> None:
        object.__setattr__(self, "code", normalise_id(self.code, "calendar code"))
        object.__setattr__(self, "holidays", frozenset(self.holidays))
        if not self.seasons:
            raise TariffError("calendar has no seasons", calendar=self.code)
        names = [season.name for season in self.seasons]
        duplicates = sorted({name for name in names if names.count(name) > 1})
        if duplicates:
            raise TariffError("duplicate season", calendar=self.code, seasons=duplicates)
        for schedule in self.schedules:
            if schedule.season not in names:
                raise TariffError(
                    "schedule names a season the calendar does not define",
                    calendar=self.code,
                    season=schedule.season,
                )
        keys = [(s.season, s.day_type) for s in self.schedules]
        if len(keys) != len(set(keys)):
            raise TariffError("duplicate day schedule", calendar=self.code)

    def season_for(self, day: date) -> Season:
        for season in self.seasons:
            if season.contains(day):
                return season
        raise TariffError("no season covers this date", calendar=self.code, date=day.isoformat())

    def day_type_for(self, day: date) -> DayType:
        if day in self.holidays:
            return DayType.HOLIDAY
        return DayType.WEEKEND if day.weekday() >= 5 else DayType.WEEKDAY

    def schedule_for(self, season: str, day_type: DayType) -> DaySchedule:
        wanted = normalise_id(season, "season name")
        for schedule in self.schedules:
            if schedule.season == wanted and schedule.day_type is day_type:
                return schedule
        for schedule in self.schedules:
            if schedule.season == wanted and schedule.day_type is self.fallback_day_type:
                return schedule
        raise TariffError(
            "no schedule for this season and day type",
            calendar=self.code,
            season=season,
            day_type=day_type.label,
        )

    def schedule_on(self, day: date) -> DaySchedule:
        return self.schedule_for(self.season_for(day).name, self.day_type_for(day))

    def period_at(self, wall: datetime) -> str:
        """The period name in force at a local wall time."""

        schedule = self.schedule_on(wall.date())
        return schedule.window_at(wall.hour * 60 + wall.minute).period

    def kind_at(self, wall: datetime) -> PeriodKind:
        schedule = self.schedule_on(wall.date())
        return schedule.window_at(wall.hour * 60 + wall.minute).kind

    @property
    def period_names(self) -> tuple[str, ...]:
        seen: list[str] = []
        for schedule in self.schedules:
            for period in schedule.periods:
                if period not in seen:
                    seen.append(period)
        return tuple(seen)

    def with_holidays(self, days: Iterable[date]) -> TouCalendar:
        return TouCalendar(
            code=self.code,
            name=self.name,
            seasons=self.seasons,
            schedules=self.schedules,
            holidays=frozenset(self.holidays | set(days)),
            fallback_day_type=self.fallback_day_type,
        )

    def describe(self) -> str:
        return (
            f"{self.code}: {len(self.seasons)} seasons, {len(self.schedules)} schedules, "
            f"{len(self.holidays)} holidays"
        )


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
