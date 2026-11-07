"""Load shapes, anomalies, benchmarks and coincidence."""

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from shunt.core.errors import DataError, SeriesError
from shunt.domain.enums import CustomerClass, DayType
from shunt.domain.quality import Quality
from shunt.domain.site import Site
from shunt.engine.analysis.anomaly import find_anomalies, median, median_absolute_deviation
from shunt.engine.analysis.benchmark import (
    class_averages,
    deviation_from_class,
    metrics_for,
    percentile,
    rank_sites,
)
from shunt.engine.analysis.coincidence import coincidence_report, system_peak
from shunt.engine.analysis.loadshape import average_shape, shape_by_day_type
from tests.builders import daily_series, instant, series, two_period_calendar


def shaped_days(days=7, peak=4, base=1):
    values = []
    for _ in range(days):
        values.extend(peak if 8 <= hour < 20 else base for hour in range(24))
    return series(values)


class TestLoadShape:
    def test_the_average_day_follows_the_shape(self, utc_zone):
        shape = average_shape(shaped_days(), utc_zone)
        assert shape.day_count == 7
        assert shape.peak_value == Decimal(4)
        assert shape.base_load == Decimal(1)
        assert shape.peak_time == "08:00"

    def test_partial_days_are_left_out(self, utc_zone):
        built = shaped_days(2).head(30)
        shape = average_shape(built, utc_zone)
        assert shape.day_count == 1

    def test_days_with_gaps_are_left_out_unless_allowed(self, utc_zone):
        built = shaped_days(2).replace_at(3, 0, Quality.MISSING)
        assert average_shape(built, utc_zone).day_count == 1
        assert average_shape(built, utc_zone, require_billable=False).day_count == 2

    def test_normalised_shape_sums_to_one(self, utc_zone):
        # Normalising divides, so the sum lands within decimal precision of
        # one rather than exactly on it.
        shape = average_shape(shaped_days(), utc_zone)
        assert abs(sum(shape.normalised()) - Decimal(1)) < Decimal("1e-24")

    def test_load_factor_of_the_shape(self, utc_zone):
        shape = average_shape(shaped_days(), utc_zone)
        assert shape.load_factor() == (Decimal(12 * 4 + 12 * 1) / Decimal(24)) / Decimal(4)

    def test_a_shape_can_become_a_settlement_profile(self, utc_zone):
        shape = average_shape(shaped_days(), utc_zone)
        profile = shape.to_profile("OBSERVED", (DayType.WEEKDAY, DayType.WEEKEND))
        assert profile.code == "OBSERVED"
        assert len(profile.shapes) == 2
        assert abs(sum(profile.shape_for(DayType.WEEKDAY)) - Decimal(1)) < Decimal("1e-24")

    def test_shapes_can_be_split_by_day_type(self, utc_zone):
        calendar = two_period_calendar()
        shapes = shape_by_day_type(shaped_days(9), utc_zone, calendar.day_type_for)
        assert set(shapes) == {DayType.WEEKDAY, DayType.WEEKEND}
        assert shapes[DayType.WEEKDAY].day_type is DayType.WEEKDAY

    def test_a_shape_needs_the_right_number_of_slots(self):
        from shunt.engine.analysis.loadshape import LoadShape

        with pytest.raises(SeriesError):
            LoadShape(60, (Decimal(1),), 1)


class TestAnomaly:
    def test_median_of_odd_and_even_counts(self):
        assert median([Decimal(3), Decimal(1), Decimal(2)]) == Decimal(2)
        assert median([Decimal(1), Decimal(2)]) == Decimal("1.5")
        with pytest.raises(SeriesError):
            median([])

    def test_deviation_is_measured_from_the_median(self):
        centre, deviation = median_absolute_deviation([Decimal(1), Decimal(2), Decimal(3)])
        assert centre == Decimal(2) and deviation == Decimal(1)

    def test_a_high_day_is_flagged(self, utc_zone):
        built = daily_series(days=10)
        built = built.replace_at(24 * 5 + 12, 400)
        report = find_anomalies(built, utc_zone)
        assert report.count == 1
        assert report.anomalies[0].is_high
        assert report.anomalies[0].day == date(2026, 1, 6)

    def test_a_steady_series_is_clean(self, utc_zone):
        built = daily_series(days=10)
        assert find_anomalies(built, utc_zone).is_clean

    def test_too_few_days_reports_nothing(self, utc_zone):
        assert find_anomalies(daily_series(days=3), utc_zone).is_clean

    def test_too_few_days_says_it_could_not_judge(self, utc_zone):
        report = find_anomalies(daily_series(days=3), utc_zone)
        assert not report.was_judged
        assert "at least 7" in report.describe()
        assert find_anomalies(daily_series(days=10), utc_zone).was_judged

    def test_a_day_off_a_flat_median_still_stands_out(self, utc_zone):
        built = shaped_days(10)
        built = built.replace_at(24 * 4 + 5, 99)
        report = find_anomalies(built, utc_zone)
        assert report.count == 1 and report.deviation == Decimal(0)

    def test_the_threshold_still_applies_when_the_mad_is_zero(self, utc_zone):
        # Eight identical days and two that differ: the MAD is zero, but a
        # step of 2 kWh is ordinary next to a step of 4 kWh.
        built = shaped_days(10)
        built = built.replace_at(24 * 8 + 2, 3).replace_at(24 * 9 + 2, 5)
        report = find_anomalies(built, utc_zone)
        assert report.deviation == 0
        assert [item.day for item in report.anomalies] == [date(2026, 1, 10)]
        assert report.anomalies[0].score == Decimal(4) / (Decimal("1.253314") * Decimal("0.6"))
        assert find_anomalies(built, utc_zone, threshold="10").is_clean

    def test_identical_days_have_nothing_to_flag(self, utc_zone):
        assert find_anomalies(shaped_days(10), utc_zone).is_clean

    @staticmethod
    def _three_shift_load(zone, first, last, start=None):
        """A flat load with a little hourly ripple, from local ``first`` to ``last``."""

        begin = start or zone.day_start(first)
        hours = int((zone.day_start(last) - begin).total_seconds() // 3600)
        return series([Decimal("3.2") + Decimal(hour % 7) / 100 for hour in range(hours)], start=begin)

    @pytest.mark.parametrize("first", [date(2026, 3, 1), date(2026, 10, 25)])
    def test_the_daylight_transition_days_are_compared_per_24_hours(self, eastern_zone, first):
        built = self._three_shift_load(eastern_zone, first, first + timedelta(days=14))
        report = find_anomalies(built, eastern_zone)
        assert report.is_clean and report.day_count == 14

    def test_days_only_partly_inside_the_series_are_not_examined(self, eastern_zone):
        # Midnight UTC is 19:00 the evening before in New York, so the first
        # local day of this series is five hours long.
        built = self._three_shift_load(eastern_zone, None, date(2026, 1, 15), start=instant(2026, 1, 1))
        report = find_anomalies(built, eastern_zone)
        assert report.is_clean
        assert report.day_count == 14

    def test_an_anomaly_reports_the_days_actual_total(self, eastern_zone):
        built = self._three_shift_load(eastern_zone, date(2026, 3, 1), date(2026, 3, 15))
        spring = built.index_of(eastern_zone.from_wall(datetime(2026, 3, 8, 12)))
        report = find_anomalies(built.replace_at(spring, 40), eastern_zone)
        assert [item.day for item in report.anomalies] == [date(2026, 3, 8)]
        assert report.anomalies[0].value == built.replace_at(spring, 40).slice_between(
            eastern_zone.day_start(date(2026, 3, 8)), eastern_zone.day_start(date(2026, 3, 9))
        ).total().value

    def test_days_with_gaps_are_not_examined(self, utc_zone):
        built = shaped_days(10).replace_at(0, 0, Quality.MISSING)
        report = find_anomalies(built, utc_zone)
        assert report.day_count == 9


class TestBenchmark:
    def _metrics(self):
        house = Site("S-1", customer_class=CustomerClass.RESIDENTIAL, floor_area_sqm=100)
        works = Site("S-2", customer_class=CustomerClass.INDUSTRIAL, floor_area_sqm=1000)
        return [
            metrics_for(house, shaped_days(7, peak=2), 7),
            metrics_for(works, shaped_days(7, peak=40, base=20), 7),
        ]

    def test_metrics_normalise_by_days_and_area(self):
        metrics = self._metrics()[0]
        assert metrics.days == 7
        assert metrics.daily_average == metrics.consumption.value / Decimal(7)
        assert metrics.intensity == metrics.consumption.value / Decimal(100)

    def test_metrics_need_a_real_period(self):
        with pytest.raises(DataError):
            metrics_for(Site("S-1"), shaped_days(1), 0)

    def test_ranking_happens_inside_a_class_by_default(self):
        results = rank_sites(self._metrics())
        assert all(result.of == 1 for result in results)
        combined = rank_sites(self._metrics(), within_class=False)
        assert {result.of for result in combined} == {2}

    def test_a_site_alone_in_its_class_has_no_percentile(self):
        results = rank_sites(self._metrics())
        assert all(result.percentile is None for result in results)
        assert not any(result.is_top_decile or result.is_bottom_decile for result in results)
        assert "no peers" in results[0].describe()

    def test_equal_values_share_a_rank(self):
        houses = [
            metrics_for(Site(site_id, customer_class=CustomerClass.RESIDENTIAL), shaped_days(7, peak=peak), 7)
            for site_id, peak in (("S-1", 4), ("S-2", 2), ("S-3", 4), ("S-4", 1))
        ]
        ranks = {result.metrics.site_id: result.rank for result in rank_sites(houses)}
        assert ranks == {"S-1": 1, "S-3": 1, "S-2": 3, "S-4": 4}

    def test_percentiles_bound_at_a_hundred(self):
        assert percentile([Decimal(1), Decimal(2)], Decimal(2)) == Decimal(100)
        assert percentile([Decimal(1), Decimal(2)], Decimal(1)) == Decimal(50)
        with pytest.raises(DataError):
            percentile([], Decimal(1))

    def test_unknown_measures_are_refused(self):
        with pytest.raises(DataError):
            rank_sites(self._metrics(), measure="vibes")

    def test_intensity_needs_a_floor_area(self):
        metrics = metrics_for(Site("S-3"), shaped_days(2), 2)
        with pytest.raises(DataError):
            rank_sites([metrics], measure="intensity")

    def test_class_averages_and_deviation(self):
        metrics = self._metrics()
        averages = class_averages(metrics)
        assert set(averages) == {CustomerClass.RESIDENTIAL, CustomerClass.INDUSTRIAL}
        deviations = deviation_from_class(metrics)
        assert deviations["S-1"] == Decimal(1)


class TestCoincidence:
    def test_the_system_peak_is_of_the_summed_load(self):
        first = series([1, 5, 1])
        second = series([4, 1, 1])
        peak = system_peak({"S-1": first, "S-2": second}, 60)
        assert peak.value == Decimal(6)
        assert peak.start == instant(hour=1)

    def test_each_site_reports_its_demand_at_that_moment(self):
        report = coincidence_report({"S-1": series([1, 5, 1]), "S-2": series([4, 1, 1])}, 60)
        first = report.entry_for("S-1")
        second = report.entry_for("S-2")
        assert first.factor == Decimal(1) and first.is_coincident
        assert second.at_system_peak_kw == Decimal(1)
        assert not second.is_coincident

    def test_diversity_is_the_sum_of_peaks_over_the_system_peak(self):
        report = coincidence_report({"S-1": series([1, 5, 1]), "S-2": series([4, 1, 1])}, 60)
        assert report.diversity_factor == Decimal(9) / Decimal(6)

    def test_an_unknown_site_has_no_entry(self):
        report = coincidence_report({"S-1": series([1, 2])}, 60)
        assert report.entry_for("S-9") is None

    def test_a_report_needs_at_least_one_series(self):
        with pytest.raises(SeriesError):
            system_peak({})
