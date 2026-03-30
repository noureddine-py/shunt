"""Grouping, totals, peaks and demand."""

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from shunt.config import lookup_zone
from shunt.errors import SeriesError
from shunt.model.quality import Quality
from shunt.series.aggregate import (
    coincident_demand,
    daily_totals,
    group_by_day,
    load_factor,
    monthly_totals,
    peak_demand,
    peak_interval,
    rolling_demand,
    rolling_sum,
    total_between,
    totals_by_day_type,
    totals_by_period,
)
from shunt.series.frame import IntervalSeries

from conftest import daily_series, instant, series, two_period_calendar

UTC = timezone.utc


class TestGrouping:
    def test_days_are_local_calendar_days(self, utc_zone):
        built = daily_series(days=3)
        groups = group_by_day(built, utc_zone)
        assert [day for day, _ in groups] == [date(2026, 1, 1), date(2026, 1, 2), date(2026, 1, 3)]
        assert all(window.count == 24 for _, window in groups)

    def test_a_short_day_has_twenty_three_hours(self, eastern_zone):
        built = IntervalSeries.from_values(datetime(2026, 3, 8, 5, tzinfo=UTC), 60, [1] * 48)
        groups = dict(group_by_day(built, eastern_zone))
        assert groups[date(2026, 3, 8)].count == 23

    def test_a_long_day_has_twenty_five_hours(self, eastern_zone):
        built = IntervalSeries.from_values(datetime(2026, 11, 1, 4, tzinfo=UTC), 60, [1] * 48)
        groups = dict(group_by_day(built, eastern_zone))
        assert groups[date(2026, 11, 1)].count == 25

    def test_daily_totals_carry_the_quality_mix(self, utc_zone):
        built = daily_series(days=2).replace_at(0, 0, Quality.MISSING)
        totals = daily_totals(built, utc_zone)
        assert totals[0].label == "2026-01-01"
        assert not totals[0].is_complete
        assert totals[1].is_complete

    def test_monthly_totals_group_by_year_and_month(self, utc_zone):
        built = IntervalSeries.from_values(datetime(2026, 1, 30, tzinfo=UTC), 60, [1] * 72)
        totals = monthly_totals(built, utc_zone)
        assert [total.label for total in totals] == ["2026-01", "2026-02"]
        assert totals[0].quantity.value == Decimal(48)

    def test_empty_series_group_to_nothing(self, utc_zone):
        assert group_by_day(IntervalSeries.empty(instant(), 60), utc_zone) == []


class TestPeriods:
    def test_totals_split_across_time_of_use_periods(self, utc_zone):
        built = series([1] * 24)
        totals = totals_by_period(built, two_period_calendar(), utc_zone)
        assert totals.quantity("OFF").value == Decimal(16)
        assert totals.quantity("PEAK").value == Decimal(8)
        assert totals.grand_total().value == Decimal(24)

    def test_an_interval_belongs_to_the_period_it_starts_in(self, utc_zone):
        built = series([1] * 24, resolution=60)
        totals = totals_by_period(built, two_period_calendar(), utc_zone)
        assert totals.require("PEAK").interval_count == 8

    def test_unbillable_intervals_count_but_do_not_add(self, utc_zone):
        built = series([1] * 24).replace_at(13, 5, Quality.MISSING)
        totals = totals_by_period(built, two_period_calendar(), utc_zone)
        peak = totals.require("PEAK")
        assert peak.interval_count == 8 and peak.quantity.value == Decimal(7)
        assert not peak.is_complete

    def test_missing_period_lookup(self, utc_zone):
        totals = totals_by_period(series([1] * 24), two_period_calendar(), utc_zone)
        assert totals.get("NOPE") is None
        with pytest.raises(SeriesError):
            totals.require("NOPE")

    def test_day_type_totals(self, utc_zone):
        built = series([1] * 72)
        totals = totals_by_day_type(built, two_period_calendar(), utc_zone)
        assert totals.quantity("weekday").value == Decimal(48)
        assert totals.quantity("weekend").value == Decimal(24)


class TestPeaks:
    def test_peak_interval_ignores_unusable_values(self):
        built = series([1, 99, 3]).replace_at(1, 99, Quality.MISSING)
        peak = peak_interval(built)
        assert peak.value == Decimal(3) and peak.index == 2

    def test_peak_of_nothing_reports_missing(self):
        blank = IntervalSeries.blank(instant(), instant(hour=2), 60)
        peak = peak_interval(blank)
        assert not peak.found and peak.quality is Quality.MISSING

    def test_rolling_sum_leaves_the_lead_in_missing(self):
        rolled = rolling_sum(series([1, 2, 3, 4]), 2)
        assert rolled.qualities[0] is Quality.MISSING
        assert rolled.values[1] == Decimal(3)
        assert rolled.values[3] == Decimal(7)

    def test_rolling_window_must_be_positive(self):
        with pytest.raises(SeriesError):
            rolling_sum(series([1]), 0)

    def test_rolling_demand_converts_to_power(self):
        # Two half-hour intervals of 1 and 2 kWh are 3 kWh in an hour: 3 kW.
        demand = rolling_demand(series([1, 2, 3], resolution=30), 60)
        assert demand.values[1] == Decimal(3)
        assert demand.values[2] == Decimal(5)

    def test_demand_window_must_fit_the_resolution(self):
        with pytest.raises(SeriesError):
            rolling_demand(series([1, 2], resolution=60), 30)

    def test_demand_needs_an_energy_series(self):
        from shunt.units import Unit

        with pytest.raises(SeriesError):
            rolling_demand(series([1, 2]).with_unit(Unit.KW), 60)

    def test_peak_demand_finds_the_worst_window(self):
        peak = peak_demand(series([1, 1, 5, 1], resolution=60), 120)
        assert peak.value == Decimal(3)

    def test_load_factor_is_average_over_peak(self):
        flat = series([2, 2, 2, 2])
        assert load_factor(flat, 60) == Decimal(1)
        peaky = series([1, 1, 1, 5])
        assert load_factor(peaky, 60) == Decimal(2) / Decimal(5)

    def test_load_factor_of_nothing_is_zero(self):
        assert load_factor(IntervalSeries.empty(instant(), 60)) == Decimal(0)

    def test_coincident_demand_reads_the_system_peak_moment(self):
        built = series([1, 4, 2])
        assert coincident_demand(built, instant(hour=1), 60) == Decimal(4)
        with pytest.raises(SeriesError):
            coincident_demand(built, instant(hour=9), 60)


def test_total_between_clips_and_ignores_gaps():
    built = series([1, 2, 3, 4]).replace_at(2, 3, Quality.MISSING)
    assert total_between(built, instant(hour=1), instant(hour=4)).value == Decimal(6)
