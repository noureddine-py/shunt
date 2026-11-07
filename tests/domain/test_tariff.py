"""Tariff declarations: components, versions and effective dating."""

from datetime import date
from decimal import Decimal

import pytest

from shunt.core.errors import TariffError
from shunt.core.money import Money, Rate
from shunt.core.units import Unit
from shunt.domain.enums import ChargeKind
from shunt.domain.tariff import (
    Block,
    BlockEnergyCharge,
    DemandCharge,
    EnergyCharge,
    ExportCredit,
    FixedCharge,
    MinimumCharge,
    ReactiveCharge,
    Tariff,
    TariffVersion,
)


def energy(code="EN", rate="0.12", period=None):
    return EnergyCharge(code, rate=Rate(rate), tou_period=period)


def version(start, end=None, components=None, calendar=None):
    return TariffVersion(
        effective_from=start,
        components=components or (energy(),),
        effective_to=end,
        calendar_code=calendar,
    )


class TestComponents:
    def test_fixed_charge_basis_is_checked(self):
        with pytest.raises(TariffError):
            FixedCharge("SC", rate=Rate("1"), basis="fortnight")

    def test_fixed_charge_must_not_be_negative(self):
        with pytest.raises(TariffError):
            FixedCharge("SC", rate=Rate("-1"))

    def test_energy_charge_must_be_priced_per_energy(self):
        with pytest.raises(TariffError):
            EnergyCharge("EN", rate=Rate("0.1", per=Unit.KW))

    def test_energy_charge_reports_its_period(self):
        component = energy(period="peak")
        assert component.is_time_of_use and component.period == "PEAK"
        assert component.kind is ChargeKind.ENERGY

    def test_blocks_must_increase_and_end_unbounded(self):
        with pytest.raises(TariffError):
            BlockEnergyCharge("B", blocks=(Block(100, Rate("0.1")), Block(50, Rate("0.2")), Block(None, Rate("0.3"))))
        with pytest.raises(TariffError):
            BlockEnergyCharge("B", blocks=(Block(100, Rate("0.1")),))

    def test_block_basis_decides_proration(self):
        component = BlockEnergyCharge(
            "B", blocks=(Block(100, Rate("0.1")), Block(None, Rate("0.2"))), basis="day"
        )
        assert component.is_prorated and component.thresholds() == (Decimal(100),)

    def test_demand_charge_must_be_priced_per_power(self):
        with pytest.raises(TariffError):
            DemandCharge("DE", rate=Rate("1", per=Unit.KWH))

    def test_demand_ratchet_is_reported(self):
        assert DemandCharge("DE", rate=Rate("1", per=Unit.KW), ratchet_percent=80).has_ratchet
        assert not DemandCharge("DE", rate=Rate("1", per=Unit.KW)).has_ratchet

    def test_reactive_threshold_is_bounded(self):
        with pytest.raises(TariffError):
            ReactiveCharge("PF", rate=Rate("0.1", per=Unit.KVARH), power_factor_threshold=0)

    def test_minimum_charge_must_not_be_negative(self):
        with pytest.raises(TariffError):
            MinimumCharge("MIN", amount=Money("-1"))

    def test_export_credit_is_stated_positive(self):
        with pytest.raises(TariffError):
            ExportCredit("FIT", rate=Rate("-0.05"))
        assert ExportCredit("FIT", rate=Rate("0.05")).kind is ChargeKind.CREDIT


class TestVersion:
    def test_a_version_needs_components(self):
        with pytest.raises(TariffError):
            TariffVersion(date(2026, 1, 1), ())

    def test_duplicate_component_codes_are_rejected(self):
        with pytest.raises(TariffError):
            TariffVersion(date(2026, 1, 1), (energy(), energy()))

    def test_a_time_of_use_component_needs_a_calendar(self):
        with pytest.raises(TariffError) as info:
            TariffVersion(date(2026, 1, 1), (energy(period="PEAK"),))
        assert "calendar" in str(info.value)

    def test_version_with_a_calendar_is_accepted(self):
        built = version(date(2026, 1, 1), components=(energy(period="PEAK"),), calendar="TOU")
        assert built.needs_calendar and built.tou_periods == ("PEAK",)

    def test_ends_must_be_after_starts(self):
        with pytest.raises(TariffError):
            version(date(2026, 2, 1), date(2026, 1, 1))

    def test_component_lookup_and_minimum(self):
        built = version(
            date(2026, 1, 1),
            components=(energy(), MinimumCharge("MIN", amount=Money("10"))),
        )
        assert built.component("en").code == "EN"
        assert built.minimum is not None
        with pytest.raises(TariffError):
            built.component("nope")

    def test_covers_is_half_open(self):
        built = version(date(2026, 1, 1), date(2026, 2, 1))
        assert built.covers(date(2026, 1, 31))
        assert not built.covers(date(2026, 2, 1))


class TestTariff:
    def test_versions_are_sorted_and_must_not_overlap(self):
        tariff = Tariff(
            "T", versions=(version(date(2026, 2, 1)), version(date(2026, 1, 1), date(2026, 2, 1)))
        )
        assert tariff.versions[0].effective_from == date(2026, 1, 1)
        with pytest.raises(TariffError):
            Tariff("T", versions=(version(date(2026, 1, 1), date(2026, 3, 1)), version(date(2026, 2, 1))))

    def test_an_open_version_cannot_be_followed(self):
        with pytest.raises(TariffError):
            Tariff("T", versions=(version(date(2026, 1, 1)), version(date(2026, 2, 1))))

    def test_version_on_finds_the_one_in_force(self):
        tariff = Tariff(
            "T", versions=(version(date(2026, 1, 1), date(2026, 2, 1)), version(date(2026, 2, 1)))
        )
        assert tariff.version_on(date(2026, 1, 15)).effective_from == date(2026, 1, 1)
        assert tariff.version_on(date(2026, 3, 1)).effective_from == date(2026, 2, 1)
        assert not tariff.has_version_on(date(2025, 12, 31))

    def test_versions_between_splits_the_range(self):
        tariff = Tariff(
            "T", versions=(version(date(2026, 1, 1), date(2026, 2, 1)), version(date(2026, 2, 1)))
        )
        spans = tariff.versions_between(date(2026, 1, 20), date(2026, 2, 10))
        assert [(start, end) for start, end, _ in spans] == [
            (date(2026, 1, 20), date(2026, 2, 1)),
            (date(2026, 2, 1), date(2026, 2, 10)),
        ]

    def test_versions_between_refuses_an_uncovered_range(self):
        tariff = Tariff("T", versions=(version(date(2026, 2, 1)),))
        with pytest.raises(TariffError):
            tariff.versions_between(date(2026, 1, 1), date(2026, 3, 1))

    def test_a_tariff_needs_a_version(self):
        with pytest.raises(TariffError):
            Tariff("T")
