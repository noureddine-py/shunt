"""Reference data: sites, meters, channels, accounts, agreements, readings."""

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from shunt.core.errors import DataError, MeterError, SettlementError
from shunt.core.identity import ChannelKey
from shunt.core.units import Unit
from shunt.domain.account import Account, BillingCycle
from shunt.domain.agreement import Agreement
from shunt.domain.channel import Channel
from shunt.domain.enums import (
    ChannelKind,
    CustomerClass,
    CycleKind,
    Direction,
    MeterStatus,
    PeriodKind,
    ReadType,
    ServiceVoltage,
)
from shunt.domain.meter import Meter
from shunt.domain.network import Feeder, LossFactors, NetworkModel, Substation
from shunt.domain.quality import Quality, QualityMix, worst
from shunt.domain.reading import IntervalRecord, RegisterRead
from shunt.domain.site import Site


class TestEnums:
    def test_parsing_accepts_aliases_and_case(self):
        assert Direction.parse("Delivered") is Direction.IMPORT
        assert ChannelKind.parse("kwh") is ChannelKind.ENERGY
        assert ReadType.parse("E") is ReadType.ESTIMATED

    def test_parsing_lists_what_it_knows(self):
        with pytest.raises(DataError) as info:
            CustomerClass.parse("royalty")
        assert "known" in info.value.context

    def test_export_contributes_a_negative_sign(self):
        assert Direction.EXPORT.sign == -1 and Direction.IMPORT.sign == 1

    def test_channel_kinds_know_whether_they_accumulate(self):
        assert ChannelKind.ENERGY.is_cumulative
        assert ChannelKind.DEMAND.is_instantaneous

    def test_period_kinds_are_ordered(self):
        assert PeriodKind.OFF_PEAK < PeriodKind.ON_PEAK < PeriodKind.CRITICAL

    def test_only_some_classes_are_demand_billed(self):
        assert CustomerClass.INDUSTRIAL.is_demand_billed
        assert not CustomerClass.RESIDENTIAL.is_demand_billed

    def test_parse_or_falls_back(self):
        assert MeterStatus.parse_or("", MeterStatus.ACTIVE) is MeterStatus.ACTIVE


class TestQuality:
    def test_combination_takes_the_worst(self):
        assert Quality.ACTUAL.combine(Quality.ESTIMATED) is Quality.ESTIMATED
        assert Quality.MISSING.combine(Quality.ACTUAL) is Quality.MISSING

    def test_billable_excludes_missing_and_suspect(self):
        assert Quality.ESTIMATED.billable and Quality.EDITED.billable
        assert not Quality.MISSING.billable and not Quality.SUSPECT.billable

    def test_worst_of_nothing_is_the_default(self):
        assert worst([]) is Quality.ACTUAL
        assert worst([], Quality.MISSING) is Quality.MISSING

    def test_mix_counts_and_describes(self):
        mix = QualityMix.of([Quality.ACTUAL, Quality.ACTUAL, Quality.MISSING])
        assert mix.total == 3 and mix.measured == 2
        assert not mix.is_complete
        assert mix.coverage() == pytest.approx(2 / 3)
        assert "missing=1" in mix.describe()

    def test_parse_defaults_to_actual_for_blank(self):
        assert Quality.parse("") is Quality.ACTUAL
        assert Quality.parse("interpolated") is Quality.ESTIMATED


class TestSite:
    def test_identifiers_are_normalised(self):
        site = Site(" s-1 ", feeder_id="f 1")
        assert site.site_id == "S-1" and site.feeder_id == "F_1"

    def test_connection_window_is_half_open(self):
        site = Site("S-1", connected_on=date(2026, 1, 10), disconnected_on=date(2026, 2, 1))
        assert not site.is_connected_on(date(2026, 1, 9))
        assert site.is_connected_on(date(2026, 1, 10))
        assert not site.is_connected_on(date(2026, 2, 1))

    def test_connected_days_clips_to_the_window(self):
        site = Site("S-1", connected_on=date(2026, 1, 10))
        assert site.connected_days(date(2026, 1, 1), date(2026, 2, 1)) == 22

    def test_disconnection_before_connection_is_rejected(self):
        with pytest.raises(DataError):
            Site("S-1", connected_on=date(2026, 2, 1), disconnected_on=date(2026, 1, 1))

    def test_floor_area_must_be_positive(self):
        with pytest.raises(DataError):
            Site("S-1", floor_area_sqm=0)

    def test_tags_are_matched_without_case(self):
        assert Site("S-1", tags=("Solar", "EV")).has_tag("solar")


class TestChannel:
    def test_defaults_take_the_unit_from_the_kind(self):
        channel = Channel("1", "M-1", kind=ChannelKind.REACTIVE)
        assert channel.unit is Unit.KVARH

    def test_the_engineering_unit_is_the_declared_unit_or_the_kind_unit(self):
        assert Channel("1", "M-1", kind=ChannelKind.DEMAND).engineering_unit is Unit.KW
        assert Channel("1", "M-1", unit=Unit.WH).engineering_unit is Unit.WH
        assert Channel("1", "M-1", unit=Unit.WH).scale(1000).unit is Unit.WH

    def test_unit_must_match_the_kind(self):
        with pytest.raises(DataError):
            Channel("1", "M-1", kind=ChannelKind.ENERGY, unit=Unit.KW)

    def test_rollover_follows_the_digit_count(self):
        assert Channel("1", "M-1", register_digits=4).rollover == Decimal(10000)

    def test_multiplier_must_be_positive(self):
        with pytest.raises(DataError):
            Channel("1", "M-1", multiplier=0)

    def test_resolution_must_divide_a_day(self):
        with pytest.raises(DataError):
            Channel("1", "M-1", resolution_minutes=7)

    def test_register_only_channels_have_no_resolution(self):
        channel = Channel("1", "M-1", resolution_minutes=None)
        assert not channel.is_interval
        with pytest.raises(DataError):
            channel.intervals_per_day()

    def test_scale_applies_the_multiplier(self):
        assert Channel("1", "M-1", multiplier=10).scale(3).value == Decimal(30)


class TestMeter:
    def test_channels_must_belong_to_the_meter(self):
        with pytest.raises(MeterError):
            Meter("M-1", "S-1", channels=(Channel("1", "M-2"),))

    def test_duplicate_channels_are_rejected(self):
        with pytest.raises(MeterError):
            Meter("M-1", "S-1", channels=(Channel("1", "M-1"), Channel("1", "M-1")))

    def test_lookup_by_id_is_normalised(self):
        meter = Meter("M-1", "S-1", channels=(Channel("a", "M-1"),))
        assert meter.channel(" a ").channel_id == "A"
        assert meter.has_channel("A") and not meter.has_channel("B")

    def test_channels_of_filters_by_kind_and_direction(self):
        meter = Meter(
            "M-1",
            "S-1",
            channels=(
                Channel("1", "M-1"),
                Channel("2", "M-1", direction=Direction.EXPORT),
                Channel("3", "M-1", kind=ChannelKind.REACTIVE),
            ),
        )
        assert len(meter.channels_of(kind=ChannelKind.ENERGY)) == 2
        assert len(meter.channels_of(direction=Direction.EXPORT)) == 1

    def test_installation_window_is_half_open(self):
        meter = Meter("M-1", "S-1", installed_on=date(2026, 1, 1), removed_on=date(2026, 2, 1))
        assert meter.is_installed_on(date(2026, 1, 31))
        assert not meter.is_installed_on(date(2026, 2, 1))

    def test_overlap_only_matters_on_one_site(self):
        first = Meter("M-1", "S-1", installed_on=date(2026, 1, 1), removed_on=date(2026, 2, 1))
        second = Meter("M-2", "S-1", installed_on=date(2026, 1, 15))
        elsewhere = Meter("M-3", "S-2", installed_on=date(2026, 1, 1))
        assert first.overlaps(second)
        assert not first.overlaps(elsewhere)

    def test_removal_before_installation_is_rejected(self):
        with pytest.raises(MeterError):
            Meter("M-1", "S-1", installed_on=date(2026, 2, 1), removed_on=date(2026, 1, 1))


class TestAccountAndAgreement:
    def test_monthly_cycles_anchor_inside_every_month(self):
        with pytest.raises(DataError):
            BillingCycle("BAD", CycleKind.MONTHLY, anchor_day=31)

    def test_fixed_day_cycles_need_a_length(self):
        with pytest.raises(DataError):
            BillingCycle("BAD", CycleKind.FIXED_DAYS, length_days=0)

    def test_nominal_days_follow_the_kind(self):
        assert BillingCycle("A").nominal_days() == 30
        assert BillingCycle("Q", CycleKind.QUARTERLY).nominal_days() == 90
        assert BillingCycle("D", CycleKind.FIXED_DAYS, length_days=28).nominal_days() == 28

    def test_account_currency_is_checked(self):
        with pytest.raises(DataError):
            Account("A-1", currency="DOLLARS")

    def test_agreement_span_is_half_open(self):
        agreement = Agreement("AG-1", "A-1", "S-1", "T-1", date(2026, 1, 1), date(2026, 2, 1))
        assert agreement.covers(date(2026, 1, 31))
        assert not agreement.covers(date(2026, 2, 1))
        assert agreement.covered_days(date(2026, 1, 15), date(2026, 3, 1)) == 17

    def test_agreement_clipping_returns_none_when_outside(self):
        agreement = Agreement("AG-1", "A-1", "S-1", "T-1", date(2026, 3, 1))
        assert agreement.clipped_to(date(2026, 1, 1), date(2026, 2, 1)) is None

    def test_overlapping_agreements_on_one_site_are_detectable(self):
        first = Agreement("AG-1", "A-1", "S-1", "T-1", date(2026, 1, 1))
        second = Agreement("AG-2", "A-2", "S-1", "T-1", date(2026, 2, 1))
        assert first.overlaps(second)

    def test_power_factor_target_is_bounded(self):
        with pytest.raises(DataError):
            Agreement("AG-1", "A-1", "S-1", "T-1", date(2026, 1, 1), power_factor_target=1.4)

    def test_ratchet_is_a_percentage(self):
        with pytest.raises(DataError):
            Agreement("AG-1", "A-1", "S-1", "T-1", date(2026, 1, 1), ratchet_percent=140)


class TestReadings:
    def test_advance_unwinds_a_rollover(self):
        key = ChannelKey.of("M-1", "1")
        first = RegisterRead(key, date(2026, 1, 1), "99800")
        second = RegisterRead(key, date(2026, 2, 1), "150")
        assert second.advance_from(first, Decimal(100000)) == Decimal(350)

    def test_advance_refuses_a_different_channel(self):
        first = RegisterRead(ChannelKey.of("M-1", "1"), date(2026, 1, 1), "1")
        second = RegisterRead(ChannelKey.of("M-2", "1"), date(2026, 2, 1), "2")
        with pytest.raises(MeterError):
            second.advance_from(first, Decimal(100000))

    def test_negative_register_is_rejected(self):
        with pytest.raises(MeterError):
            RegisterRead(ChannelKey.of("M-1", "1"), date(2026, 1, 1), "-1")

    def test_final_reads_sort_after_ordinary_ones(self):
        key = ChannelKey.of("M-1", "1")
        ordinary = RegisterRead(key, date(2026, 1, 1), "10")
        final = RegisterRead(key, date(2026, 1, 1), "12", read_type=ReadType.FINAL)
        assert ordinary.sort_key() < final.sort_key()

    def test_interval_records_need_an_aware_start(self):
        with pytest.raises(MeterError):
            IntervalRecord(ChannelKey.of("M-1", "1"), datetime(2026, 1, 1), 30, 1)

    def test_interval_end_and_containment(self):
        record = IntervalRecord(
            ChannelKey.of("M-1", "1"), datetime(2026, 1, 1, tzinfo=timezone.utc), 30, 1
        )
        assert record.end == datetime(2026, 1, 1, 0, 30, tzinfo=timezone.utc)
        assert record.contains(datetime(2026, 1, 1, 0, 15, tzinfo=timezone.utc))
        assert not record.contains(record.end)


class TestNetwork:
    def test_feeder_loss_factor_follows_the_percentage(self):
        feeder = Feeder("F-1", "SUB-1", loss_percent="4")
        assert feeder.loss_factor == Decimal("1.04")

    def test_loss_percent_is_bounded(self):
        with pytest.raises(DataError):
            Feeder("F-1", "SUB-1", loss_percent=120)

    def test_feeder_must_name_a_known_substation(self):
        model = NetworkModel()
        with pytest.raises(SettlementError, match="unknown substation"):
            model.add_feeder(Feeder("F-1", "SUB-1"))

    def test_a_feeder_with_no_loss_figure_settles_at_its_voltage(self):
        model = NetworkModel(losses=LossFactors(((ServiceVoltage.SECONDARY, Decimal("7")),)))
        model.add_substation(Substation("SUB-1"))
        model.add_feeder(Feeder("F-1", "SUB-1"))
        model.add_feeder(Feeder("F-2", "SUB-1", loss_percent="3"))
        assert Feeder("F-9", "SUB-1").loss_factor is None
        assert model.loss_factor_for("F-1", ServiceVoltage.SECONDARY) == Decimal("1.07")
        assert model.loss_factor_for("F-2", ServiceVoltage.SECONDARY) == Decimal("1.03")

    def test_loss_factor_falls_back_to_the_voltage_table(self):
        model = NetworkModel(losses=LossFactors(((ServiceVoltage.PRIMARY, Decimal("2")),), Decimal("6")))
        assert model.loss_factor_for(None, ServiceVoltage.PRIMARY) == Decimal("1.02")
        assert model.loss_factor_for(None, ServiceVoltage.SECONDARY) == Decimal("1.06")

    def test_feeders_of_lists_by_substation(self):
        model = NetworkModel()
        model.add_substation(Substation("SUB-1"))
        model.add_feeder(Feeder("F-1", "SUB-1"))
        model.add_feeder(Feeder("F-2", "SUB-1"))
        assert len(model.feeders_of("sub-1")) == 2
