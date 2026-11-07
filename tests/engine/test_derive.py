"""Consumption, demand, netting and losses."""

from datetime import date
from decimal import Decimal

import pytest

from shunt.core.errors import DataError, MeterError, RatingError, SeriesError, SettlementError
from shunt.core.identity import ChannelKey
from shunt.core.units import Quantity
from shunt.domain.channel import Channel
from shunt.domain.enums import ReadType, ServiceVoltage
from shunt.domain.network import Feeder, LossFactors, NetworkModel, Substation
from shunt.domain.quality import Quality
from shunt.domain.reading import RegisterRead
from shunt.domain.site import Site
from shunt.engine.derive.consumption import consumption_between, spans_from_reads, total_consumption
from shunt.engine.derive.demand import (
    apply_ratchet,
    billing_demand,
    demand_by_period,
    measured_demand,
    peak_history,
)
from shunt.engine.derive.losses import gross_up, gross_up_series, loss_factor_for_site
from shunt.engine.derive.netting import NettingPolicy, net_series, net_totals
from tests.builders import series, two_period_calendar

KEY = ChannelKey.of("M-1", "1")


def read(day, register, read_type=ReadType.ACTUAL, quality=Quality.ACTUAL):
    return RegisterRead(KEY, day, register, read_type=read_type, quality=quality)


class TestConsumption:
    def test_spans_are_built_from_consecutive_reads(self):
        channel = Channel("1", "M-1")
        spans = spans_from_reads(
            [read(date(2026, 1, 1), "100"), read(date(2026, 2, 1), "250")], channel
        )
        assert len(spans) == 1
        assert spans[0].quantity.value == Decimal(150)
        assert spans[0].days == 31

    def test_the_multiplier_is_applied(self):
        channel = Channel("1", "M-1", multiplier=10)
        spans = spans_from_reads([read(date(2026, 1, 1), "10"), read(date(2026, 1, 2), "12")], channel)
        assert spans[0].quantity.value == Decimal(20)

    def test_a_rollover_is_unwound(self):
        channel = Channel("1", "M-1", register_digits=5)
        spans = spans_from_reads(
            [read(date(2026, 1, 1), "99900"), read(date(2026, 1, 2), "150")], channel
        )
        assert spans[0].quantity.value == Decimal(250)
        assert spans[0].rolled_over

    def test_an_estimated_read_makes_the_span_estimated(self):
        channel = Channel("1", "M-1")
        spans = spans_from_reads(
            [read(date(2026, 1, 1), "0"), read(date(2026, 2, 1), "100", ReadType.ESTIMATED)],
            channel,
        )
        assert spans[0].is_estimated

    def test_reads_from_another_channel_are_refused(self):
        channel = Channel("9", "M-9")
        with pytest.raises(MeterError):
            spans_from_reads([read(date(2026, 1, 1), "0")], channel)

    def test_proration_splits_a_span_by_days(self):
        channel = Channel("1", "M-1")
        spans = spans_from_reads(
            [read(date(2026, 1, 1), "0"), read(date(2026, 1, 31), "300")], channel
        )
        assert spans[0].daily_average().value == Decimal(10)
        assert spans[0].prorated_to(date(2026, 1, 1), date(2026, 1, 11)).value == Decimal(100)

    def test_consumption_between_marks_a_partial_span_estimated(self):
        channel = Channel("1", "M-1")
        spans = spans_from_reads(
            [read(date(2026, 1, 1), "0"), read(date(2026, 1, 31), "300")], channel
        )
        quantity, quality = consumption_between(spans, date(2026, 1, 1), date(2026, 1, 11))
        assert quantity.value == Decimal(100)
        assert quality is Quality.ESTIMATED

    def test_consumption_between_a_whole_span_stays_actual(self):
        channel = Channel("1", "M-1")
        spans = spans_from_reads(
            [read(date(2026, 1, 1), "0"), read(date(2026, 1, 31), "300")], channel
        )
        _, quality = consumption_between(spans, date(2026, 1, 1), date(2026, 1, 31))
        assert quality is Quality.ACTUAL

    def test_consumption_with_no_spans_is_missing(self):
        quantity, quality = consumption_between((), date(2026, 1, 1), date(2026, 2, 1))
        assert quantity.is_zero and quality is Quality.MISSING

    def test_total_consumption_needs_spans(self):
        with pytest.raises(MeterError):
            total_consumption(())


class TestDemand:
    def test_measured_demand_is_the_worst_rolling_window(self):
        result = measured_demand(series([1, 1, 5, 1], resolution=60), 60)
        assert result.measured_kw == Decimal(5)
        assert result.billing_kw == Decimal(5)

    def test_ratchet_lifts_but_never_lowers(self):
        assert apply_ratchet(10, [100], 80) == Decimal(80)
        assert apply_ratchet(90, [100], 80) == Decimal(90)
        assert apply_ratchet(10, [], 80) == Decimal(10)

    def test_ratchet_percent_is_validated(self):
        with pytest.raises(RatingError):
            apply_ratchet(10, [100], 140)

    def test_billing_demand_applies_ratchet_then_minimum_then_contract(self):
        measured = measured_demand(series([1, 1, 2, 1], resolution=60), 60)
        result = billing_demand(measured, history_kw=[100], ratchet_percent=50, minimum_kw=60, contract_kw=80)
        assert result.measured_kw == Decimal(2)
        assert result.billing_kw == Decimal(80)
        assert len(result.notes) == 3

    def test_billing_demand_leaves_a_high_measurement_alone(self):
        measured = measured_demand(series([10, 10], resolution=60), 60)
        result = billing_demand(measured, history_kw=[5], ratchet_percent=80)
        assert result.billing_kw == Decimal(10) and not result.notes

    def test_demand_by_period_attributes_to_the_window_end(self, utc_zone):
        # Peak runs from noon to eight, so the last four hours are off-peak.
        built = series([1] * 12 + [5] * 8 + [2] * 4)
        results = demand_by_period(built, two_period_calendar(), utc_zone, 60)
        assert results["PEAK"].measured_kw == Decimal(5)
        assert results["OFF"].measured_kw == Decimal(2)

    def test_peak_history_takes_the_most_recent_months(self):
        peaks = {date(2026, month, 1): Decimal(month) for month in range(1, 13)}
        assert peak_history(peaks, 3) == (Decimal(12), Decimal(11), Decimal(10))
        with pytest.raises(RatingError):
            peak_history(peaks, 0)


class TestNetting:
    def test_gross_netting_leaves_both_sides_alone(self):
        imports, exports = series([5, 0]), series([0, 4])
        position = net_totals(imports, exports, NettingPolicy.GROSS)
        assert position.imported.value == Decimal(5)
        assert position.exported.value == Decimal(4)

    def test_interval_netting_keeps_only_the_net_side(self):
        imports, exports = series([5, 1]), series([1, 4])
        billable_import, billable_export = net_series(imports, exports, NettingPolicy.INTERVAL)
        assert billable_import.values == (Decimal(4), Decimal(0))
        assert billable_export.values == (Decimal(0), Decimal(3))

    def test_period_netting_offsets_across_the_whole_period(self):
        imports, exports = series([5, 1]), series([1, 4])
        position = net_totals(imports, exports, NettingPolicy.PERIOD)
        assert position.imported.value == Decimal(1)
        assert position.exported.is_zero

    def test_period_netting_can_leave_a_net_exporter(self):
        position = net_totals(series([1, 1]), series([5, 5]), NettingPolicy.PERIOD)
        assert position.is_net_exporter and position.exported.value == Decimal(8)

    def test_period_netting_is_not_an_interval_operation(self):
        with pytest.raises(SeriesError):
            net_series(series([1]), series([1]), NettingPolicy.PERIOD)

    def test_policy_parsing(self):
        assert NettingPolicy.parse("per-interval") is NettingPolicy.INTERVAL
        with pytest.raises(DataError):
            NettingPolicy.parse("vibes")


class TestLosses:
    def test_gross_up_adds_the_loss(self):
        result = gross_up(Quantity("100"), "1.05")
        assert result.losses.value == Decimal("5.00")
        assert result.network.value == Decimal("105.00")
        assert result.loss_percent == Decimal("5.00")

    def test_a_non_positive_factor_is_refused(self):
        with pytest.raises(SettlementError):
            gross_up(Quantity("100"), 0)
        with pytest.raises(SettlementError):
            gross_up_series(series([1]), -1)

    def test_gross_up_series_keeps_quality(self):
        built = series([1, 2]).replace_at(0, 1, Quality.ESTIMATED)
        grossed = gross_up_series(built, "2")
        assert grossed.values == (Decimal(2), Decimal(4))
        assert grossed.qualities[0] is Quality.ESTIMATED

    def test_site_loss_factor_prefers_the_feeder(self):
        model = NetworkModel(losses=LossFactors(default_percent=Decimal(10)))
        model.add_substation(Substation("SUB"))
        model.add_feeder(Feeder("F-1", "SUB", loss_percent=3))
        on_feeder = Site("S-1", feeder_id="F-1", voltage=ServiceVoltage.SECONDARY)
        elsewhere = Site("S-2", voltage=ServiceVoltage.SECONDARY)
        assert loss_factor_for_site(on_feeder, model) == Decimal("1.03")
        assert loss_factor_for_site(elsewhere, model) == Decimal("1.10")
        assert loss_factor_for_site(elsewhere, None) == Decimal(1)


class TestSameDayReads:
    """Two reads on one day: the energy between them belongs to that day."""

    def reads(self):  # noqa: ANN201
        return [
            read(date(2026, 1, 1), "100"),
            read(date(2026, 1, 31), "400"),
            read(date(2026, 1, 31), "410"),
            read(date(2026, 2, 28), "700"),
        ]

    def test_no_energy_is_lost_when_a_period_boundary_follows_them(self):
        spans = spans_from_reads(self.reads(), Channel("1", "M-1"))
        january, january_quality = consumption_between(spans, date(2026, 1, 1), date(2026, 2, 1))
        february, _ = consumption_between(spans, date(2026, 2, 1), date(2026, 3, 1))
        assert (january + february).value == Decimal("600")
        assert january_quality is not Quality.MISSING

    def test_the_same_day_span_lands_wholly_on_its_day(self):
        spans = spans_from_reads(self.reads(), Channel("1", "M-1"))
        same_day = spans[1]
        assert (same_day.days, same_day.covered_days) == (0, 1)
        assert same_day.prorated_to(date(2026, 1, 31), date(2026, 2, 1)).value == Decimal("10")
        assert same_day.prorated_to(date(2026, 2, 1), date(2026, 3, 1)).is_zero
        whole, quality = consumption_between([same_day], date(2026, 1, 31), date(2026, 2, 1))
        assert (whole.value, quality) == (Decimal("10"), Quality.ACTUAL)


class TestDoubtfulRollover:
    def test_a_rollover_near_the_top_of_the_dial_is_trusted(self):
        channel = Channel("1", "M-1", register_digits=5)
        spans = spans_from_reads([read(date(2026, 1, 1), "99900"), read(date(2026, 2, 1), "150")], channel)
        assert spans[0].quantity.value == Decimal("250")
        assert spans[0].rolled_over and not spans[0].rollover_doubtful
        assert spans[0].quality is Quality.ACTUAL

    def test_a_small_drop_is_flagged_instead_of_billed_as_a_full_turn(self):
        channel = Channel("1", "M-1", register_digits=5)
        spans = spans_from_reads([read(date(2026, 1, 1), "9990"), read(date(2026, 2, 1), "9980")], channel)
        assert spans[0].quantity.value == Decimal("99990")
        assert spans[0].rollover_doubtful
        assert spans[0].quality is Quality.SUSPECT
        assert "doubtful rollover" in spans[0].describe()
