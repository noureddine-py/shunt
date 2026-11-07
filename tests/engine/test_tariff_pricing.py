"""Blocks, proration and the pricing of individual components."""

from datetime import date
from decimal import Decimal

import pytest

from shunt.core.errors import RatingError, TariffError
from shunt.core.money import Money, Rate
from shunt.core.units import Quantity, Unit
from shunt.domain.quality import Quality
from shunt.domain.tariff import (
    Block,
    BlockEnergyCharge,
    DemandCharge,
    EnergyCharge,
    ExportCredit,
    FixedCharge,
    MinimumCharge,
    ReactiveCharge,
)
from shunt.engine.tariff.blocks import block_amounts, effective_rate, split_into_blocks
from shunt.engine.tariff.components import (
    apply_minimum,
    excess_reactive,
    power_factor,
    price_blocks,
    price_demand,
    price_energy,
    price_export,
    price_fixed,
    price_reactive,
)
from shunt.engine.tariff.proration import (
    ProrationBasis,
    ProrationFactor,
    daily_amount,
    factor_for,
    prorate_amount,
    prorate_threshold,
    split_days,
)

BLOCKS = (Block(500, Rate("0.10")), Block(1000, Rate("0.15")), Block(None, Rate("0.25")))


class TestBlocks:
    def test_energy_fills_the_blocks_in_order(self):
        shares = split_into_blocks(1200, BLOCKS)
        assert [share.quantity for share in shares] == [Decimal(500), Decimal(500), Decimal(200)]

    def test_a_part_filled_block_stops_the_rest(self):
        shares = split_into_blocks(300, BLOCKS)
        assert [share.quantity for share in shares] == [Decimal(300), Decimal(0), Decimal(0)]
        assert not shares[0].is_full

    def test_thresholds_scale_for_a_daily_basis(self):
        shares = split_into_blocks(1200, BLOCKS, threshold_scale=2)
        assert shares[0].quantity == Decimal(1000)
        assert shares[1].quantity == Decimal(200)

    def test_amounts_follow_the_block_rates(self):
        pairs = block_amounts(1200, BLOCKS)
        assert [amount.amount for _, amount in pairs] == [
            Decimal("50.000000"),
            Decimal("75.000000"),
            Decimal("50.000000"),
        ]

    def test_effective_rate_is_the_blended_price(self):
        assert effective_rate(1200, BLOCKS).quantized().value == Decimal("0.145833")

    def test_effective_rate_of_nothing_is_zero(self):
        assert effective_rate(0, BLOCKS).is_zero

    def test_negative_energy_and_bad_scales_are_refused(self):
        with pytest.raises(TariffError):
            split_into_blocks(-1, BLOCKS)
        with pytest.raises(TariffError):
            split_into_blocks(1, BLOCKS, threshold_scale=0)
        with pytest.raises(TariffError):
            split_into_blocks(1, ())


class TestProration:
    def test_factor_over_a_nominal_month(self):
        factor = factor_for(date(2026, 1, 12), date(2026, 2, 1))
        assert factor.billed_days == 20 and factor.nominal_days == 30
        assert factor.is_partial

    def test_calendar_basis_uses_the_month_length(self):
        factor = factor_for(date(2026, 2, 1), date(2026, 2, 15), ProrationBasis.CALENDAR_DAYS)
        assert factor.nominal_days == 28

    def test_no_proration_returns_one(self):
        factor = factor_for(date(2026, 1, 1), date(2026, 1, 5), ProrationBasis.NONE)
        assert factor.value == Decimal(1) and not factor.is_partial

    def test_amounts_and_thresholds_scale_together(self):
        factor = ProrationFactor(15, 30, ProrationBasis.NOMINAL_DAYS)
        assert prorate_amount(Money("100"), factor).amount == Decimal(50)
        assert prorate_threshold(500, factor) == Decimal(250)

    def test_daily_amount_multiplies_by_days(self):
        assert daily_amount(Rate("0.35"), 31).amount == Decimal("10.850000")
        with pytest.raises(TariffError):
            daily_amount(Rate("0.35"), -1)

    def test_split_days_around_a_boundary(self):
        assert split_days(date(2026, 1, 1), date(2026, 2, 1), date(2026, 1, 15)) == (14, 17)
        assert split_days(date(2026, 1, 1), date(2026, 2, 1), date(2025, 1, 1)) == (0, 31)
        assert split_days(date(2026, 1, 1), date(2026, 2, 1), date(2027, 1, 1)) == (31, 0)

    def test_basis_parsing(self):
        assert ProrationBasis.parse("actual") is ProrationBasis.CALENDAR_DAYS
        with pytest.raises(TariffError):
            ProrationBasis.parse("guesswork")

    def test_nominal_days_must_be_positive(self):
        with pytest.raises(TariffError):
            ProrationFactor(1, 0, ProrationBasis.NOMINAL_DAYS)


class TestComponentPricing:
    def test_a_daily_fixed_charge_multiplies_by_days(self):
        charge = price_fixed(FixedCharge("SC", rate=Rate("0.40", per=Unit.NONE)), 31)
        assert charge.amount.rounded().amount == Decimal("12.40")
        assert "31 days" in charge.detail[0]

    def test_a_period_fixed_charge_prorates(self):
        component = FixedCharge("SC", rate=Rate("30", per=Unit.NONE), basis="period")
        factor = ProrationFactor(15, 30, ProrationBasis.NOMINAL_DAYS)
        charge = price_fixed(component, 15, factor)
        assert charge.amount.amount == Decimal(15)

    def test_energy_pricing_carries_quantity_rate_and_period(self):
        charge = price_energy(EnergyCharge("ON", rate=Rate("0.20"), tou_period="PEAK"), Quantity("100"))
        assert charge.amount.amount == Decimal("20.000000")
        assert charge.period == "PEAK"

    def test_energy_pricing_refuses_a_negative_quantity(self):
        with pytest.raises(RatingError):
            price_energy(EnergyCharge("EN", rate=Rate("0.2")), Quantity("-1"))

    def test_block_pricing_emits_one_line_per_used_block(self):
        component = BlockEnergyCharge("EN", blocks=BLOCKS)
        charges = price_blocks(component, Quantity("600"))
        assert [charge.code for charge in charges] == ["EN.1", "EN.2"]

    def test_a_daily_block_charge_needs_days(self):
        component = BlockEnergyCharge("EN", blocks=BLOCKS, basis="day")
        with pytest.raises(RatingError):
            price_blocks(component, Quantity("600"))
        charges = price_blocks(component, Quantity("600"), days=2)
        assert len(charges) == 1

    def test_demand_pricing_notes_a_lifted_figure(self):
        component = DemandCharge("DE", rate=Rate("10", per=Unit.KW))
        charge = price_demand(component, 80, measured_kw=50)
        assert charge.amount.amount == Decimal("800.000000")
        assert "measured 50 kW" in charge.detail[0]

    def test_power_factor_and_excess_reactive(self):
        assert power_factor(100, 0) == Decimal(1)
        assert power_factor(0, 0) == Decimal(1)
        assert power_factor(0, 10) == Decimal(0)
        assert power_factor(100, Decimal("32.8684")).quantize(Decimal("0.001")) == Decimal("0.950")
        assert excess_reactive(100, 20, "0.95") == Decimal(0)
        assert excess_reactive(100, 50, "0.95") > 0

    def test_reactive_pricing_only_bills_the_excess(self):
        component = ReactiveCharge("PF", rate=Rate("0.05", per=Unit.KVARH))
        assert price_reactive(component, Quantity("100"), Quantity("10", Unit.KVARH)) is None
        charge = price_reactive(component, Quantity("100"), Quantity("60", Unit.KVARH))
        assert charge is not None and charge.quantity.unit is Unit.KVARH

    def test_reactive_threshold_is_validated(self):
        with pytest.raises(RatingError):
            excess_reactive(100, 10, 0)

    def test_export_credit_is_a_credit(self):
        charge = price_export(ExportCredit("FIT", rate=Rate("0.05")), Quantity("100"))
        assert charge.is_credit
        assert charge.signed_amount.amount == Decimal("-5.000000")

    def test_minimum_tops_a_small_bill_up(self):
        component = MinimumCharge("MIN", amount=Money("20"))
        small = price_energy(EnergyCharge("EN", rate=Rate("0.1")), Quantity("50"))
        top_up = apply_minimum(component, [small])
        assert top_up is not None and top_up.amount.amount == Decimal("15.000000")

    def test_minimum_leaves_a_large_bill_alone(self):
        component = MinimumCharge("MIN", amount=Money("1"))
        big = price_energy(EnergyCharge("EN", rate=Rate("0.1")), Quantity("500"))
        assert apply_minimum(component, [big]) is None

    def test_quality_travels_onto_the_charge(self):
        charge = price_energy(EnergyCharge("EN", rate=Rate("0.1")), Quantity("10"), Quality.ESTIMATED)
        assert charge.quality is Quality.ESTIMATED
        assert "EN energy" in charge.describe()
