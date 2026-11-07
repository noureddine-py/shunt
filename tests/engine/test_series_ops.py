"""Arithmetic and resampling over series."""

from decimal import Decimal

import pytest

from shunt.core.errors import SeriesError
from shunt.core.units import Unit
from shunt.domain.quality import Quality
from shunt.engine.series import ops
from shunt.engine.series.frame import IntervalSeries
from tests.builders import instant, series


class TestAlignment:
    def test_align_clips_to_the_overlap(self):
        left = series([1, 2, 3])
        right = series([10, 20], start=instant(hour=1))
        first, second = ops.align(left, right)
        assert first.count == second.count == 2
        assert first.start == instant(hour=1)

    def test_align_of_disjoint_series_is_empty(self):
        first, second = ops.align(series([1]), series([2], start=instant(hour=5)))
        assert first.is_empty and second.is_empty

    def test_align_refuses_different_resolutions(self):
        with pytest.raises(SeriesError):
            ops.align(series([1]), series([1], resolution=30))


class TestArithmetic:
    def test_add_and_subtract_over_the_overlap(self):
        left = series([1, 2, 3])
        right = series([10, 20], start=instant(hour=1))
        assert ops.add(left, right).values == (Decimal(12), Decimal(23))
        assert ops.subtract(left, right).values == (Decimal(-8), Decimal(-17))

    def test_quality_degrades_to_the_worst_input(self):
        left = series([1, 2]).replace_at(0, 1, Quality.ESTIMATED)
        result = ops.add(left, series([1, 1]))
        assert result.qualities == (Quality.ESTIMATED, Quality.ACTUAL)

    def test_maximum_and_minimum_are_elementwise(self):
        left, right = series([1, 5]), series([3, 2])
        assert ops.maximum_of(left, right).values == (Decimal(3), Decimal(5))
        assert ops.minimum_of(left, right).values == (Decimal(1), Decimal(2))

    def test_scale_and_negate(self):
        assert ops.scale(series([1, 2]), "2.5").values == (Decimal("2.5"), Decimal("5.0"))
        assert ops.negate(series([1, -2])).values == (Decimal(-1), Decimal(2))

    def test_combining_different_units_is_refused(self):
        with pytest.raises(SeriesError):
            ops.add(series([1]), series([1]).with_unit(Unit.KW))

    def test_sum_series_needs_at_least_one(self):
        with pytest.raises(SeriesError):
            ops.sum_series([])
        assert ops.sum_series([series([1, 1]), series([2, 2])]).values == (Decimal(3), Decimal(3))


class TestClampAndShift:
    def test_clamp_bounds_values_and_can_flag_them(self):
        clamped = ops.clamp(series([1, 10]), upper=5, quality=Quality.SUSPECT)
        assert clamped.values == (Decimal(1), Decimal(5))
        assert clamped.qualities == (Quality.ACTUAL, Quality.SUSPECT)

    def test_clamp_bounds_must_not_be_inverted(self):
        with pytest.raises(SeriesError):
            ops.clamp(series([1]), lower=10, upper=1)

    def test_shift_moves_the_window_only(self):
        shifted = ops.shift(series([1, 2]), 2)
        assert shifted.start == instant(hour=2)
        assert shifted.values == (Decimal(1), Decimal(2))


class TestResample:
    def test_downsampling_sums_energy(self):
        built = series([1, 2, 3, 4], resolution=30)
        assert ops.resample(built, 60).values == (Decimal(3), Decimal(7))

    def test_downsampling_can_average_or_take_the_maximum(self):
        built = series([1, 3, 2, 8], resolution=30)
        assert ops.resample(built, 60, "mean").values == (Decimal(2), Decimal(5))
        assert ops.resample(built, 60, "max").values == (Decimal(3), Decimal(8))

    def test_upsampling_splits_energy_evenly(self):
        built = series([2], resolution=60)
        assert ops.resample(built, 30).values == (Decimal(1), Decimal(1))

    def test_upsampling_repeats_an_averaged_series(self):
        built = series([2], resolution=60)
        assert ops.resample(built, 30, "mean").values == (Decimal(2), Decimal(2))

    def test_downsampling_needs_whole_blocks(self):
        with pytest.raises(SeriesError):
            ops.resample(series([1, 2, 3], resolution=30), 60)

    def test_downsampling_needs_an_aligned_start(self):
        built = series([1, 2], start=instant(minute=30), resolution=30)
        with pytest.raises(SeriesError):
            ops.resample(built, 60)

    def test_quality_of_a_coarse_interval_is_the_worst_of_its_parts(self):
        built = series([1, 2], resolution=30).replace_at(1, 2, Quality.ESTIMATED)
        assert ops.resample(built, 60).qualities == (Quality.ESTIMATED,)

    def test_unknown_rule_is_refused(self):
        with pytest.raises(SeriesError):
            ops.resample(series([1]), 30, "median")

    def test_same_resolution_returns_the_series(self):
        built = series([1])
        assert ops.resample(built, 60) is built


class TestConversion:
    def test_energy_to_power_divides_by_the_interval_length(self):
        built = series([1, 2], resolution=30)
        power = ops.to_power(built)
        assert power.unit is Unit.KW
        assert power.values == (Decimal(2), Decimal(4))

    def test_power_to_energy_is_the_inverse(self):
        power = series([2, 4], resolution=30).with_unit(Unit.KW)
        assert ops.to_energy(power).values == (Decimal(1), Decimal(2))

    def test_conversion_checks_the_unit(self):
        with pytest.raises(SeriesError):
            ops.to_power(series([1]).with_unit(Unit.KW))
        with pytest.raises(SeriesError):
            ops.to_energy(series([1]))


class TestFill:
    def test_fill_replaces_only_unusable_intervals(self):
        primary = IntervalSeries.blank(instant(), instant(hour=3), 60).replace_at(0, 5, Quality.ACTUAL)
        secondary = series([9, 9, 9])
        filled = ops.fill_from(primary, secondary)
        assert filled.values == (Decimal(5), Decimal(9), Decimal(9))
        assert filled.qualities[0] is Quality.ACTUAL
        assert filled.qualities[1] is Quality.ESTIMATED

    def test_fill_ignores_unusable_source_intervals(self):
        primary = IntervalSeries.blank(instant(), instant(hour=2), 60)
        secondary = series([9, 9]).replace_at(1, 9, Quality.SUSPECT)
        filled = ops.fill_from(primary, secondary)
        assert filled.qualities[1] is Quality.MISSING

    def test_fill_refuses_mismatched_resolutions(self):
        with pytest.raises(SeriesError):
            ops.fill_from(series([1]), series([1], resolution=30))
