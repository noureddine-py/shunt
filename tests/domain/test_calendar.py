"""Seasons, windows and time-of-use calendars."""

from datetime import date, datetime
from decimal import Decimal

import pytest

from shunt.core.errors import DataError, TariffError
from shunt.domain.calendar import (
    FLAT_PERIOD,
    CalendarLibrary,
    DaySchedule,
    Season,
    TouCalendar,
    TouWindow,
    flat_calendar,
)
from shunt.domain.enums import DayType, PeriodKind
from shunt.engine.tariff.calendar import day_type_counts, period_minutes, period_share
from tests.builders import two_period_calendar


class TestSeason:
    def test_contains_inside_the_year(self):
        summer = Season("SUMMER", 6, 1, 9, 30)
        assert summer.contains(date(2026, 7, 4))
        assert not summer.contains(date(2026, 10, 1))

    def test_a_season_may_wrap_the_year_end(self):
        winter = Season("WINTER", 10, 1, 5, 31)
        assert winter.wraps_year_end
        assert winter.contains(date(2026, 12, 25))
        assert winter.contains(date(2026, 2, 2))
        assert not winter.contains(date(2026, 7, 1))

    def test_month_and_day_are_range_checked(self):
        with pytest.raises(TariffError):
            Season("BAD", 13, 1, 12, 31)


class TestWindow:
    def test_half_open_containment(self):
        window = TouWindow("PEAK", PeriodKind.ON_PEAK, 720, 1200)
        assert window.contains(720) and window.contains(1199)
        assert not window.contains(1200)
        assert window.length_minutes == 480

    def test_a_window_may_wrap_midnight(self):
        night = TouWindow("NIGHT", PeriodKind.OFF_PEAK, 1380, 360)
        assert night.wraps_midnight
        assert night.contains(1400 % 1440) or night.contains(30)
        assert night.length_minutes == 60 + 360
        assert night.spans() == ((1380, 1440), (0, 360))

    def test_an_empty_window_is_rejected(self):
        with pytest.raises(TariffError):
            TouWindow("BAD", PeriodKind.OFF_PEAK, 60, 60)

    def test_minutes_are_range_checked(self):
        with pytest.raises(TariffError):
            TouWindow("BAD", PeriodKind.OFF_PEAK, 0, 2000)


class TestDaySchedule:
    def test_windows_must_cover_the_whole_day(self):
        with pytest.raises(TariffError) as info:
            DaySchedule("S", DayType.WEEKDAY, (TouWindow("PEAK", PeriodKind.ON_PEAK, 0, 720),))
        assert "cover" in str(info.value)

    def test_windows_must_not_overlap(self):
        with pytest.raises(TariffError) as info:
            DaySchedule(
                "S",
                DayType.WEEKDAY,
                (
                    TouWindow("A", PeriodKind.OFF_PEAK, 0, 800),
                    TouWindow("B", PeriodKind.ON_PEAK, 700, 1440),
                ),
            )
        assert "overlap" in str(info.value)

    def test_minutes_by_period_adds_repeated_windows(self):
        schedule = DaySchedule(
            "S",
            DayType.WEEKDAY,
            (
                TouWindow("OFF", PeriodKind.OFF_PEAK, 0, 360),
                TouWindow("PEAK", PeriodKind.ON_PEAK, 360, 1080),
                TouWindow("OFF", PeriodKind.OFF_PEAK, 1080, 1440),
            ),
        )
        assert schedule.minutes_by_period() == {"OFF": 720, "PEAK": 720}
        assert schedule.periods == ("OFF", "PEAK")

    def test_window_at_finds_the_covering_window(self):
        schedule = two_period_calendar().schedule_for("ALLYEAR", DayType.WEEKDAY)
        assert schedule.window_at(800).period == "PEAK"


class TestCalendar:
    def test_period_at_uses_season_day_type_and_window(self):
        calendar = two_period_calendar()
        assert calendar.period_at(datetime(2026, 1, 5, 13, 0)) == "PEAK"
        assert calendar.period_at(datetime(2026, 1, 5, 3, 0)) == "OFF"
        assert calendar.period_at(datetime(2026, 1, 3, 13, 0)) == "OFF"

    def test_holidays_take_the_holiday_schedule_or_fall_back(self):
        calendar = two_period_calendar().with_holidays([date(2026, 1, 5)])
        assert calendar.day_type_for(date(2026, 1, 5)) is DayType.HOLIDAY
        assert calendar.period_at(datetime(2026, 1, 5, 13, 0)) == "PEAK"

    def test_kind_at_reports_the_window_kind(self):
        assert two_period_calendar().kind_at(datetime(2026, 1, 5, 13, 0)) is PeriodKind.ON_PEAK

    def test_a_date_outside_every_season_is_an_error(self):
        calendar = TouCalendar(
            code="PARTIAL",
            seasons=(Season("SUMMER", 6, 1, 9, 30),),
            schedules=(
                DaySchedule(
                    "SUMMER",
                    DayType.WEEKDAY,
                    (TouWindow("ALL", PeriodKind.OFF_PEAK, 0, 1440),),
                ),
            ),
        )
        with pytest.raises(TariffError):
            calendar.period_at(datetime(2026, 1, 5, 13, 0))

    def test_schedules_must_name_a_defined_season(self):
        with pytest.raises(TariffError):
            TouCalendar(
                code="BAD",
                seasons=(Season("SUMMER", 6, 1, 9, 30),),
                schedules=(
                    DaySchedule(
                        "WINTER",
                        DayType.WEEKDAY,
                        (TouWindow("ALL", PeriodKind.OFF_PEAK, 0, 1440),),
                    ),
                ),
            )

    def test_period_names_are_listed_in_order(self):
        assert two_period_calendar().period_names == ("OFF", "PEAK")

    def test_a_calendar_needs_a_season(self):
        with pytest.raises(TariffError):
            TouCalendar(code="EMPTY")


class TestCalendarLibrary:
    def test_a_flat_calendar_has_one_period_all_day(self):
        calendar = flat_calendar()
        assert calendar.period_names == (FLAT_PERIOD,)
        assert period_minutes(calendar, date(2026, 1, 1), date(2026, 1, 3)) == {FLAT_PERIOD: 2880}

    def test_period_minutes_and_shares_across_a_week(self):
        calendar = two_period_calendar()
        minutes = period_minutes(calendar, date(2026, 1, 5), date(2026, 1, 12))
        assert minutes["PEAK"] == 5 * 480
        shares = period_share(calendar, date(2026, 1, 5), date(2026, 1, 12))
        assert sum(shares.values()) == Decimal(1)

    def test_day_type_counts(self):
        counts = day_type_counts(two_period_calendar(), date(2026, 1, 5), date(2026, 1, 12))
        assert counts["weekday"] == 5 and counts["weekend"] == 2

    def test_library_lookup_falls_back_to_the_default(self):
        library = CalendarLibrary([two_period_calendar("TOU")])
        assert library.get(None).code == "FLAT"
        assert library.get("TOU").code == "TOU"
        assert "TOU" in library and len(library) == 1

    def test_unknown_calendar_is_an_error(self):
        with pytest.raises(DataError, match="unknown calendar"):
            CalendarLibrary().require("NOPE")

    def test_backwards_ranges_are_refused(self):
        with pytest.raises(TariffError):
            period_minutes(flat_calendar(), date(2026, 2, 1), date(2026, 1, 1))
