"""Time zones, daylight transitions and calendar arithmetic."""

from datetime import date, datetime, timedelta, timezone

import pytest

from shunt.core.config import lookup_zone
from shunt.core.errors import ConfigError, DataError
from shunt.core.timeutil import (
    DstRule,
    TimeZoneSpec,
    add_months,
    ceil_to,
    days_between,
    floor_to,
    format_instant,
    iter_days,
    minutes_of_day,
    month_end,
    month_start,
    parse_date,
    parse_instant,
    parse_wall,
)

UTC = timezone.utc


def test_parse_instant_accepts_z_and_offsets():
    assert parse_instant("2026-03-08T12:00:00Z") == datetime(2026, 3, 8, 12, tzinfo=UTC)
    assert parse_instant("2026-03-08T07:00:00-05:00") == datetime(2026, 3, 8, 12, tzinfo=UTC)


def test_parse_instant_assumes_utc_when_no_offset_is_given():
    assert parse_instant("2026-03-08T12:00:00").tzinfo is UTC


def test_parse_wall_refuses_an_offset():
    with pytest.raises(DataError):
        parse_wall("2026-03-08T12:00:00Z")


def test_parse_date_reports_the_bad_value():
    with pytest.raises(DataError):
        parse_date("8 March")


def test_format_instant_is_stable():
    assert format_instant(datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)) == "2026-01-02T03:04:05Z"


def test_eastern_offset_changes_across_the_spring_transition():
    zone = lookup_zone("NA_EASTERN")
    assert zone.to_wall(datetime(2026, 1, 4, 16, tzinfo=UTC)).hour == 11
    assert zone.to_wall(datetime(2026, 7, 4, 16, tzinfo=UTC)).hour == 12


def test_days_are_short_and_long_across_transitions():
    zone = lookup_zone("NA_EASTERN")
    assert zone.day_length(date(2026, 3, 8)) == timedelta(hours=23)
    assert zone.day_length(date(2026, 11, 1)) == timedelta(hours=25)
    assert zone.day_length(date(2026, 6, 1)) == timedelta(hours=24)


def test_southern_hemisphere_daylight_wraps_the_year():
    zone = lookup_zone("AU_EASTERN")
    assert zone.is_daylight(datetime(2026, 1, 15, 0, tzinfo=UTC))
    assert not zone.is_daylight(datetime(2026, 6, 15, 0, tzinfo=UTC))


def test_missing_wall_time_is_rejected():
    zone = lookup_zone("NA_EASTERN")
    with pytest.raises(DataError):
        zone.from_wall(datetime(2026, 3, 8, 2, 30))


def test_ambiguous_wall_time_resolves_by_preference():
    zone = lookup_zone("NA_EASTERN")
    ambiguous = datetime(2026, 11, 1, 1, 30)
    daylight = zone.from_wall(ambiguous, prefer_daylight=True)
    standard = zone.from_wall(ambiguous, prefer_daylight=False)
    assert standard - daylight == timedelta(hours=1)


def test_zone_requires_both_ends_of_a_daylight_rule():
    with pytest.raises(ConfigError):
        TimeZoneSpec("BROKEN", 0, 60, dst_start=DstRule(3, 6, 2))


def test_zone_requires_a_shift_with_a_rule():
    with pytest.raises(ConfigError):
        TimeZoneSpec("BROKEN", 0, 0, DstRule(3, 6, 2), DstRule(11, 6, 1))


def test_last_weekday_rule_finds_the_final_occurrence():
    zone = lookup_zone("EU_CENTRAL")
    start, end = zone.transitions(2026)
    assert start.month == 3 and start.day >= 25
    assert end.month == 10 and end.day >= 25


def test_add_months_clamps_to_the_end_of_short_months():
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert add_months(date(2026, 3, 15), -2) == date(2026, 1, 15)


def test_month_bounds_and_day_counts():
    assert month_start(date(2026, 2, 17)) == date(2026, 2, 1)
    assert month_end(date(2026, 2, 17)) == date(2026, 2, 28)
    assert days_between(date(2026, 1, 1), date(2026, 2, 1)) == 31


def test_iter_days_is_half_open():
    days = list(iter_days(date(2026, 1, 1), date(2026, 1, 4)))
    assert days == [date(2026, 1, 1), date(2026, 1, 2), date(2026, 1, 3)]


def test_iter_days_refuses_a_backwards_range():
    with pytest.raises(DataError):
        list(iter_days(date(2026, 1, 4), date(2026, 1, 1)))


def test_floor_and_ceil_snap_to_the_grid():
    moment = datetime(2026, 1, 1, 0, 47, tzinfo=UTC)
    assert floor_to(moment, timedelta(minutes=30)).minute == 30
    assert ceil_to(moment, timedelta(minutes=30)).hour == 1
    exact = datetime(2026, 1, 1, 1, 0, tzinfo=UTC)
    assert ceil_to(exact, timedelta(minutes=30)) == exact


def test_minutes_of_day():
    assert minutes_of_day(datetime(2026, 1, 1, 13, 45)) == 825


class TestMidnightTransitions:
    """Zones that change their clocks at midnight."""

    zone = TimeZoneSpec("CL", -240, 60, DstRule(9, 6, 1, 0), DstRule(4, 6, 1, 0))

    def test_the_spring_forward_day_begins_when_the_clocks_jump(self):
        day = date(2026, 9, 6)
        start = self.zone.day_start(day)
        assert start == datetime(2026, 9, 6, 4, 0, tzinfo=UTC)
        assert self.zone.to_wall(start) == datetime(2026, 9, 6, 1, 0)
        assert self.zone.local_date(start) == day
        assert self.zone.day_length(day) == timedelta(hours=23)
        assert self.zone.day_length(date(2026, 9, 5)) == timedelta(hours=24)

    def test_the_fall_back_day_is_twenty_five_hours_long(self):
        assert self.zone.day_length(date(2026, 4, 4)) == timedelta(hours=25)
        assert self.zone.day_start(date(2026, 4, 5)) == datetime(2026, 4, 5, 4, 0, tzinfo=UTC)

    def test_other_missing_wall_times_are_still_errors(self):
        with pytest.raises(DataError):
            self.zone.from_wall(datetime(2026, 9, 6, 0, 30))
