"""Validation, estimation and editing."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal

import pytest

from shunt.core.diagnostics import DiagnosticLog, Severity
from shunt.core.errors import DataError
from shunt.core.units import Unit
from shunt.domain.channel import Channel
from shunt.domain.enums import ChannelKind, Direction
from shunt.domain.quality import Quality
from shunt.engine.vee.edits import Edit, EditLog, apply_edits
from shunt.engine.vee.estimate import EstimationMethod, EstimationPolicy, estimate
from shunt.engine.vee.pipeline import VeeSettings, run_vee
from shunt.engine.vee.rules import (
    CapacityRule,
    FlatlineRule,
    MissingDataRule,
    NegativeValueRule,
    SpikeRule,
    ValidationContext,
    ZeroRunRule,
    run_rules,
)
from tests.builders import channel_key, instant, series


def with_gap(values, indices, quality=Quality.MISSING):
    built = series(values)
    for index in indices:
        built = built.replace_at(index, 0, quality)
    return built


class TestRules:
    def test_missing_rule_finds_the_gaps(self):
        outcome = MissingDataRule().check(with_gap([1, 2, 3], [1]), ValidationContext())
        assert outcome.indices == (1,)

    def test_negative_values_are_an_error_on_import(self):
        outcome = NegativeValueRule().check(series([1, -2]), ValidationContext())
        assert outcome.indices == (1,) and outcome.severity is Severity.ERROR

    def test_negative_values_are_allowed_on_export_channels(self):
        channel = Channel("1", "M-1", direction=Direction.EXPORT)
        outcome = NegativeValueRule().check(series([1, -2]), ValidationContext(channel=channel))
        assert not outcome.triggered

    def test_negative_values_are_allowed_on_net_channels(self):
        channel = Channel("3", "M-1", direction=Direction.NET)
        outcome = NegativeValueRule().check(series([1, -2]), ValidationContext(channel=channel))
        assert not outcome.triggered

    def test_spikes_are_measured_against_the_local_average(self):
        built = series([1] * 20 + [50] + [1] * 20)
        outcome = SpikeRule().check(built, ValidationContext(spike_multiple=Decimal(4)))
        assert outcome.indices == (20,)

    def test_spikes_are_not_looked_for_on_export_channels(self):
        channel = Channel("2", "M-1", direction=Direction.EXPORT)
        built = series([0] * 20 + [50] + [0] * 20)
        outcome = SpikeRule().check(built, ValidationContext(channel=channel))
        assert not outcome.triggered

    def test_flatline_needs_a_run_of_equal_non_zero_values(self):
        rule = FlatlineRule()
        context = ValidationContext(flatline_length=3)
        assert rule.check(series([5, 5, 5, 1]), context).indices == (0, 1, 2)
        assert not rule.check(series([0, 0, 0, 1]), context).triggered
        assert not rule.check(series([5, 5, 1, 1]), context).triggered

    def test_zero_runs_are_reported_but_not_downgraded(self):
        outcome = ZeroRunRule().check(series([0, 0, 0, 1]), ValidationContext(zero_run_length=3))
        assert outcome.triggered and outcome.quality is None
        assert outcome.apply(series([0, 0, 0, 1])).qualities[0] is Quality.ACTUAL

    def test_a_zero_run_after_real_consumption_is_reported(self):
        context = ValidationContext(zero_run_length=4)
        outcome = ZeroRunRule().check(series([5, 0, 0, 0, 0, 3]), context)
        assert outcome.indices == (1, 2, 3, 4)

    def test_a_zero_run_at_the_end_of_the_series_is_reported(self):
        context = ValidationContext(zero_run_length=3)
        assert ZeroRunRule().check(series([2, 1, 0, 0, 0]), context).indices == (2, 3, 4)

    def test_a_zero_run_does_not_swallow_the_gap_before_it(self):
        context = ValidationContext(zero_run_length=3)
        outcome = ZeroRunRule().check(with_gap([9, 0, 0, 0, 0], [0]), context)
        assert outcome.indices == (1, 2, 3, 4)

    def test_a_gap_splits_a_zero_run(self):
        context = ValidationContext(zero_run_length=3)
        assert not ZeroRunRule().check(with_gap([0, 0, 1, 0, 0], [2]), context).triggered

    def test_capacity_rule_uses_the_channel_resolution(self):
        channel = Channel("1", "M-1", resolution_minutes=30)
        context = ValidationContext(channel=channel, capacity_kw=Decimal(10))
        outcome = CapacityRule().check(series([4, 6], resolution=30), context)
        assert outcome.indices == (1,)

    def test_capacity_rule_takes_the_interval_length_from_the_series(self):
        # An hour at 6 kWh is 6 kW: inside a 10 kW connection, with or
        # without a channel to say how long an interval is.
        context = ValidationContext(capacity_kw=Decimal(10))
        assert CapacityRule().check(series([6, 11], resolution=60), context).indices == (1,)

    def test_capacity_rule_compares_demand_readings_as_they_stand(self):
        channel = Channel("1", "M-1", kind=ChannelKind.DEMAND, resolution_minutes=15)
        context = ValidationContext(channel=channel, capacity_kw=Decimal(10))
        readings = series([6, 9, 12], resolution=15).with_unit(Unit.KW)
        assert CapacityRule().check(readings, context).indices == (2,)

    def test_capacity_rule_scales_values_to_kilowatt_hours(self):
        channel = Channel("1", "M-1", unit=Unit.WH, resolution_minutes=60)
        context = ValidationContext(channel=channel, capacity_kw=Decimal(10))
        readings = series([6000, 12000], resolution=60).with_unit(Unit.WH)
        assert CapacityRule().check(readings, context).indices == (1,)

    def test_capacity_rule_does_not_judge_reactive_energy(self):
        channel = Channel("1", "M-1", kind=ChannelKind.REACTIVE, resolution_minutes=60)
        context = ValidationContext(channel=channel, capacity_kw=Decimal(1))
        readings = series([50], resolution=60).with_unit(Unit.KVARH)
        assert not CapacityRule().check(readings, context).triggered

    def test_capacity_rule_is_silent_without_a_limit(self):
        assert not CapacityRule().check(series([1000]), ValidationContext()).triggered

    def test_run_rules_applies_every_flag_and_logs(self):
        log = DiagnosticLog()
        built = series([1, 1, 1, 1, 40, -1])
        report = run_rules(built, ValidationContext(flatline_length=4, spike_multiple=Decimal(4)), log=log)
        codes = {outcome.code for outcome in report.triggered}
        assert {"vee.flatline", "vee.spike", "vee.negative"} <= codes
        assert len(log) >= 3
        assert report.flagged_intervals >= 5

    def test_report_lookup_by_code(self):
        report = run_rules(series([1, 2]))
        assert report.outcome("vee.missing") is not None
        assert report.outcome("nope") is None
        assert report.describe() == "no rules triggered"


class TestEstimation:
    def test_linear_fill_interpolates_between_neighbours(self):
        result = estimate(with_gap([10, 0, 0, 40], [1, 2]))
        assert result.series.values == (Decimal(10), Decimal(20), Decimal(30), Decimal(40))
        assert result.series.qualities[1] is Quality.ESTIMATED
        assert result.filled_intervals == 2

    def test_edge_gaps_are_left_alone_by_default(self):
        result = estimate(with_gap([0, 1, 2], [0]))
        assert result.skipped_intervals == 1
        assert result.series.qualities[0] is Quality.MISSING

    def test_edge_gaps_can_be_filled_when_allowed(self):
        policy = EstimationPolicy(method=EstimationMethod.ZERO, allow_edges=True)
        result = estimate(with_gap([0, 1, 2], [0]), policy)
        assert result.filled_intervals == 1

    def test_gaps_longer_than_the_policy_are_skipped(self):
        policy = EstimationPolicy(max_gap_intervals=1)
        result = estimate(with_gap([1, 0, 0, 4], [1, 2]), policy)
        assert result.skipped_intervals == 2

    def test_previous_day_fill_copies_the_same_time_yesterday(self):
        values = [float(hour) for hour in range(24)] * 2
        built = series(values)
        built = built.replace_at(30, 0, Quality.MISSING)
        policy = EstimationPolicy(method=EstimationMethod.PREVIOUS_DAY, fallback=EstimationMethod.NONE)
        result = estimate(built, policy)
        assert result.series.values[30] == Decimal(6)

    def test_the_fallback_runs_when_the_first_method_cannot(self):
        values = [1.0] * 24 + [2.0] * 24
        built = series(values).replace_at(0, 0, Quality.MISSING)
        policy = EstimationPolicy(
            method=EstimationMethod.PREVIOUS_DAY,
            fallback=EstimationMethod.ZERO,
            allow_edges=True,
        )
        result = estimate(built, policy)
        assert result.filled[0].method is EstimationMethod.ZERO

    def test_profile_fill_averages_the_history(self):
        history = series([2.0] * 24 + [4.0] * 24)
        built = series([0.0] * 24, start=instant(day=3)).with_values(
            [0] * 24, [Quality.MISSING] * 24
        )
        policy = EstimationPolicy(
            method=EstimationMethod.PROFILE,
            fallback=EstimationMethod.NONE,
            allow_edges=True,
        )
        result = estimate(built, policy, history)
        assert result.series.values[0] == Decimal(3)

    @staticmethod
    def _local_hours(zone, first_day, days):
        """An hourly series whose every value is the local hour it starts in."""

        start = zone.day_start(first_day)
        end = zone.day_start(first_day + timedelta(days=days))
        hours = int((end - start).total_seconds() // 3600)
        values = [zone.to_wall(start + timedelta(hours=step)).hour for step in range(hours)]
        return series(values, start=start)

    @pytest.mark.parametrize("day", [date(2026, 3, 8), date(2026, 11, 1)])
    def test_previous_day_copies_the_same_local_time_across_a_transition(self, eastern_zone, day):
        built = self._local_hours(eastern_zone, day - timedelta(days=1), 2)
        gap = built.index_of(eastern_zone.from_wall(datetime.combine(day, time(18))))
        built = built.replace_at(gap, 0, Quality.MISSING)
        policy = EstimationPolicy(method=EstimationMethod.PREVIOUS_DAY, zone=eastern_zone)
        assert estimate(built, policy).series.values[gap] == Decimal(18)

    def test_previous_day_in_utc_is_the_same_instant_a_day_earlier(self, eastern_zone):
        built = self._local_hours(eastern_zone, date(2026, 3, 7), 2)
        gap = built.index_of(eastern_zone.from_wall(datetime(2026, 3, 8, 18)))
        built = built.replace_at(gap, 0, Quality.MISSING)
        policy = EstimationPolicy(method=EstimationMethod.PREVIOUS_DAY)
        assert estimate(built, policy).series.values[gap] == Decimal(17)

    def test_profile_slots_are_local_times_of_day(self, eastern_zone):
        history = self._local_hours(eastern_zone, date(2026, 3, 5), 3)
        built = self._local_hours(eastern_zone, date(2026, 3, 9), 1)
        built = built.with_values(built.values, [Quality.MISSING] * built.count)
        policy = EstimationPolicy(
            method=EstimationMethod.PROFILE,
            fallback=EstimationMethod.NONE,
            allow_edges=True,
            zone=eastern_zone,
        )
        result = estimate(built, policy, history)
        assert result.series.values == tuple(Decimal(hour) for hour in range(24))

    def test_no_estimation_leaves_everything_alone(self):
        policy = EstimationPolicy(method=EstimationMethod.NONE)
        result = estimate(with_gap([1, 0, 3], [1]), policy)
        assert result.filled == () and result.skipped_intervals == 1

    def test_method_parsing(self):
        assert EstimationMethod.parse("interpolate") is EstimationMethod.LINEAR
        with pytest.raises(DataError):
            EstimationMethod.parse("astrology")

    def test_negative_gap_limits_are_refused(self):
        with pytest.raises(DataError):
            EstimationPolicy(max_gap_intervals=-1)


class TestBoundaries:
    def test_a_gap_exactly_at_the_limit_is_filled_and_one_longer_is_not(self):
        policy = EstimationPolicy(max_gap_intervals=3, fallback=EstimationMethod.NONE)
        filled = estimate(with_gap([1, 0, 0, 0, 5], [1, 2, 3]), policy)
        assert filled.filled_intervals == 3 and filled.series.is_complete()
        skipped = estimate(with_gap([1, 0, 0, 0, 0, 6], [1, 2, 3, 4]), policy)
        assert skipped.filled == () and skipped.skipped_intervals == 4

    def test_interpolation_cannot_reach_a_gap_at_either_end_even_when_edges_are_allowed(self):
        policy = EstimationPolicy(allow_edges=True, fallback=EstimationMethod.NONE)
        assert estimate(with_gap([0, 2, 3], [0]), policy).skipped_intervals == 1
        assert estimate(with_gap([1, 2, 0], [2]), policy).skipped_intervals == 1

    def test_a_flatline_running_to_the_end_of_the_series_is_found(self):
        context = ValidationContext(flatline_length=3)
        assert FlatlineRule().check(series([1, 5, 5, 5]), context).indices == (1, 2, 3)

    def test_a_value_among_neighbours_that_average_zero_is_not_judged_a_spike(self):
        # Any multiple of zero is zero, so every reading after an idle spell
        # would be "a spike"; the rule declines to judge rather than flag them.
        built = series([0] * 20 + [50] + [0] * 20)
        assert not SpikeRule().check(built, ValidationContext()).triggered

    def test_validation_never_improves_an_intervals_quality(self):
        values = [1, 1, 1, 1, 0] * 3 + [40, 1, -3, 1, 0]
        marks = [Quality.ACTUAL, Quality.EDITED, Quality.ESTIMATED, Quality.SUSPECT, Quality.MISSING] * 4
        built = series(values).with_values(values, marks)
        flagged = run_rules(built, ValidationContext(flatline_length=2, spike_multiple=Decimal(4))).series
        assert all(after.rank >= before.rank for before, after in zip(built.qualities, flagged.qualities))

    def test_estimation_leaves_every_usable_interval_as_it_was(self):
        built = with_gap([1, 2, 3, 4, 5, 6], [1, 4]).replace_at(2, 9, Quality.EDITED)
        result = estimate(built).series
        for index, mark in enumerate(built.qualities):
            if mark.billable:
                assert (result.values[index], result.qualities[index]) == (built.values[index], mark)
            else:
                assert result.qualities[index] is Quality.ESTIMATED

    @pytest.mark.parametrize(("day", "hours"), [(date(2026, 3, 8), 23), (date(2026, 11, 1), 25)])
    def test_a_transition_day_is_validated_and_filled_interval_by_interval(self, eastern_zone, day, hours):
        start = eastern_zone.day_start(day)
        built = series([1.0 + (hour % 3) for hour in range(hours)], start=start)
        built = built.replace_at(10, 0, Quality.MISSING).replace_at(11, 0, Quality.MISSING)
        outcome = run_vee(built)
        assert outcome.raw.count == hours and outcome.raw.end == eastern_zone.day_start(day + timedelta(days=1))
        assert outcome.validation.outcome("vee.missing").indices == (10, 11)
        assert outcome.is_billable and outcome.estimation.filled_intervals == 2


class TestEdits:
    def test_an_edit_replaces_one_interval(self):
        key = channel_key()
        built = series([1, 2, 3], key=key)
        result = apply_edits(built, [Edit(key, instant(hour=1), 9, "meter fault", "ops")])
        assert result.series.values[1] == Decimal(9)
        assert result.series.qualities[1] is Quality.EDITED
        assert result.changed == 1

    def test_an_edit_outside_the_series_is_rejected(self):
        key = channel_key()
        built = series([1], key=key)
        result = apply_edits(built, [Edit(key, instant(hour=9), 1)])
        assert result.rejected and "outside" in result.rejected[0][1]

    def test_an_edit_for_another_channel_is_rejected(self):
        built = series([1], key=channel_key("M-1"))
        result = apply_edits(built, [Edit(channel_key("M-2"), instant(), 1)])
        assert result.rejected

    def test_an_edit_must_carry_a_usable_value(self):
        with pytest.raises(DataError):
            Edit(channel_key(), instant(), 1, quality=Quality.MISSING)

    def test_an_edit_cannot_pass_itself_off_as_a_measurement(self):
        with pytest.raises(DataError):
            Edit(channel_key(), instant(), 1, quality=Quality.ACTUAL)
        assert Edit(channel_key(), instant(), 1, quality=Quality.ESTIMATED).quality is Quality.ESTIMATED

    def test_an_edit_between_interval_boundaries_is_rejected(self):
        key = channel_key()
        built = series([1, 2, 3], key=key)
        result = apply_edits(built, [Edit(key, instant(hour=1, minute=30), 9)])
        assert result.series.values == built.values
        assert result.rejected and "boundary" in result.rejected[0][1]

    def test_each_applied_edit_records_what_it_replaced(self):
        key = channel_key()
        built = series([1, 2, 3], key=key)
        result = apply_edits(built, [Edit(key, instant(hour=1), 9, "meter fault", "ops")])
        change = result.changes[0]
        assert change.index == 1
        assert (change.previous_value, change.previous_quality) == (Decimal(2), Quality.ACTUAL)
        assert "2 [actual] -> 9 [edited] by ops (meter fault)" in change.describe()

    def test_a_second_edit_to_one_interval_shows_the_first_was_overruled(self):
        key = channel_key()
        built = series([1, 2, 3], key=key)
        edits = [Edit(key, instant(hour=1), 9, author="ops"), Edit(key, instant(hour=1), 7, author="lead")]
        result = apply_edits(built, edits)
        assert result.series.values[1] == Decimal(7)
        assert [change.previous_value for change in result.changes] == [Decimal(2), Decimal(9)]
        assert result.changed == 1 and len(result.applied) == 2

    def test_edit_diagnostics_follow_the_order_the_edits_were_given(self):
        key = channel_key()
        built = series([1, 2, 3], key=key)
        edits = [
            Edit(key, instant(hour=0), 5, "swap", "ops"),
            Edit(key, instant(hour=9), 5),
            Edit(key, instant(hour=2), 6),
        ]
        log = DiagnosticLog()
        apply_edits(built, edits, log)
        assert [entry.code for entry in log] == ["vee.edit_applied", "vee.edit_rejected", "vee.edit_applied"]
        first = log.entries[0].context
        assert first["previous"] == "1 [actual]" and first["author"] == "ops" and first["reason"] == "swap"

    def test_edit_log_filters(self):
        key = channel_key()
        log = EditLog([Edit(key, instant(), 1), Edit(channel_key("M-2"), instant(hour=2), 2)])
        assert len(log.for_channel(key)) == 1
        assert len(log.between(instant(hour=1), instant(hour=3))) == 1


class TestPipeline:
    def test_the_stages_run_in_order(self):
        key = channel_key()
        built = series([10, 0, 0, 40, 500], key=key)
        built = built.replace_at(1, 0, Quality.MISSING).replace_at(2, 0, Quality.MISSING)
        edits = [Edit(key, instant(hour=4), 45, "meter fault", "ops")]
        outcome = run_vee(built, edits=edits)
        assert outcome.final.values == (
            Decimal(10),
            Decimal(20),
            Decimal(30),
            Decimal(40),
            Decimal(45),
        )
        assert outcome.final.qualities[4] is Quality.EDITED
        assert outcome.is_billable
        assert outcome.changed_intervals == 3

    def test_settings_can_carry_the_channel(self):
        channel = Channel("1", "M-1", direction=Direction.EXPORT)
        settings = VeeSettings().for_channel(channel)
        assert settings.validation.channel is channel

    def test_estimation_can_be_switched_off(self):
        built = with_gap([1, 0, 3], [1])
        outcome = run_vee(built, VeeSettings().without_estimation())
        assert not outcome.is_billable
        assert outcome.estimation.filled == ()

    def test_raw_series_is_preserved(self):
        built = with_gap([1, 0, 3], [1])
        outcome = run_vee(built)
        assert outcome.raw.qualities[1] is Quality.MISSING
        assert outcome.final.qualities[1] is Quality.ESTIMATED
