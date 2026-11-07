"""Calendars, spans and the rating engine."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from conftest import two_period_calendar

from shunt.core.errors import DataError, RatingError, TariffError
from shunt.core.money import Money, Rate
from shunt.core.units import Quantity, Unit
from shunt.domain.agreement import Agreement
from shunt.domain.calendar import FLAT_PERIOD, CalendarLibrary, flat_calendar
from shunt.domain.quality import Quality
from shunt.domain.tariff import (
    Block,
    BlockEnergyCharge,
    DemandCharge,
    EnergyCharge,
    ExportCredit,
    FixedCharge,
    MinimumCharge,
    Tariff,
    TariffLibrary,
    TariffVersion,
)
from shunt.engine.derive.demand import DemandResult
from shunt.engine.tariff.calendar import day_type_counts, period_minutes, period_share
from shunt.engine.tariff.engine import Determinants, RatingContext, rate_period, rate_version
from shunt.engine.tariff.proration import ProrationBasis
from shunt.engine.tariff.schedule import RateSpan, spans_for, spans_for_agreement


def flat_version(rate="0.10", start=date(2026, 1, 1), end=None):
    return TariffVersion(
        effective_from=start,
        components=(
            FixedCharge("SC", rate=Rate("1", per=Unit.NONE)),
            EnergyCharge("EN", rate=Rate(rate)),
        ),
        effective_to=end,
    )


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


class TestSchedule:
    def test_spans_split_at_a_version_boundary(self):
        tariff = Tariff(
            "T",
            versions=(flat_version(end=date(2026, 2, 1)), flat_version("0.12", date(2026, 2, 1))),
        )
        spans = spans_for(tariff, date(2026, 1, 20), date(2026, 2, 10))
        assert [span.days for span in spans] == [12, 9]
        assert spans[0].tariff_code == "T"

    def test_agreement_spans_are_clipped_to_the_agreement(self):
        tariff = Tariff("T", versions=(flat_version(),))
        agreement = Agreement("AG", "A", "S", "T", date(2026, 1, 20))
        spans = spans_for_agreement(agreement, tariff, date(2026, 1, 1), date(2026, 2, 1))
        assert spans[0].start_on == date(2026, 1, 20) and spans[0].days == 12

    def test_an_agreement_outside_the_range_yields_nothing(self):
        tariff = Tariff("T", versions=(flat_version(),))
        agreement = Agreement("AG", "A", "S", "T", date(2026, 5, 1))
        assert spans_for_agreement(agreement, tariff, date(2026, 1, 1), date(2026, 2, 1)) == ()

    def test_the_agreement_must_be_on_the_tariff(self):
        tariff = Tariff("T", versions=(flat_version(),))
        agreement = Agreement("AG", "A", "S", "OTHER", date(2026, 1, 1))
        with pytest.raises(TariffError):
            spans_for_agreement(agreement, tariff, date(2026, 1, 1), date(2026, 2, 1))

    def test_an_empty_span_is_rejected(self):
        with pytest.raises(TariffError):
            RateSpan(date(2026, 1, 1), date(2026, 1, 1), flat_version(), "T")

    def test_library_holds_tariffs_by_code(self):
        library = TariffLibrary([Tariff("T", versions=(flat_version(),))])
        assert library.require("t").code == "T"
        assert "T" in library and len(library) == 1
        assert library.get("NOPE") is None


class TestDeterminants:
    def test_flat_determinants_expose_one_period(self):
        determinants = Determinants.flat(30, Quantity("100"))
        assert determinants.periods == (FLAT_PERIOD,)
        assert determinants.energy_for(None).value == Decimal(100)
        assert determinants.energy_for(FLAT_PERIOD).value == Decimal(100)

    def test_an_unknown_period_is_an_error(self):
        with pytest.raises(RatingError):
            Determinants.flat(30, Quantity("100")).energy_for("PEAK")

    def test_export_and_demand_lookups_are_forgiving(self):
        determinants = Determinants(days=30)
        assert determinants.export_for("PEAK").is_zero
        assert determinants.demand_for("PEAK") is None

    def test_scaling_multiplies_every_quantity(self):
        determinants = Determinants.flat(30, Quantity("100")).scaled("0.5")
        assert determinants.energy_for(None).value == Decimal(50)

    def test_negative_days_are_refused(self):
        with pytest.raises(RatingError):
            Determinants(days=-1)


class TestRating:
    def test_a_flat_tariff_prices_days_and_energy(self):
        result = rate_version(flat_version(), Determinants.flat(31, Quantity("500")))
        assert [charge.code for charge in result.charges] == ["SC", "EN"]
        assert result.subtotal.rounded().amount == Decimal("81.00")

    def test_zero_energy_produces_no_energy_line(self):
        result = rate_version(flat_version(), Determinants.flat(31, Quantity("0")))
        assert [charge.code for charge in result.charges] == ["SC"]

    def test_a_minimum_charge_tops_the_bill_up(self):
        version = TariffVersion(
            date(2026, 1, 1),
            (EnergyCharge("EN", rate=Rate("0.1")), MinimumCharge("MIN", amount=Money("25"))),
        )
        result = rate_version(version, Determinants.flat(31, Quantity("100")))
        assert result.subtotal.rounded().amount == Decimal("25.00")
        assert "minimum charge applied" in result.notes

    def test_time_of_use_components_read_their_own_period(self):
        version = TariffVersion(
            date(2026, 1, 1),
            (
                EnergyCharge("ON", rate=Rate("0.20"), tou_period="PEAK"),
                EnergyCharge("OFF", rate=Rate("0.05"), tou_period="OFF"),
            ),
            calendar_code="TOU",
        )
        determinants = Determinants(
            days=31,
            energy=(("PEAK", Quantity("100")), ("OFF", Quantity("400"))),
        )
        result = rate_version(version, determinants)
        assert result.subtotal.amount == Decimal("40.000000")

    def test_demand_is_lifted_by_the_component_ratchet(self):
        version = TariffVersion(
            date(2026, 1, 1),
            (DemandCharge("DE", rate=Rate("10", per=Unit.KW), ratchet_percent=80),),
        )
        determinants = Determinants(
            days=31,
            energy=((FLAT_PERIOD, Quantity("0")),),
            overall_demand=DemandResult(measured_kw=Decimal(50), billing_kw=Decimal(50)),
        )
        context = RatingContext(demand_history_kw=(Decimal(100),))
        result = rate_version(version, determinants, context)
        assert result.charges[0].quantity.value == Decimal(80)

    def test_demand_without_a_determinant_is_an_error(self):
        version = TariffVersion(date(2026, 1, 1), (DemandCharge("DE", rate=Rate("10", per=Unit.KW)),))
        with pytest.raises(RatingError):
            rate_version(version, Determinants.flat(31, Quantity("100")))

    def test_export_credit_reduces_the_subtotal(self):
        version = TariffVersion(
            date(2026, 1, 1),
            (EnergyCharge("EN", rate=Rate("0.10")), ExportCredit("FIT", rate=Rate("0.05"))),
        )
        determinants = Determinants(
            days=31,
            energy=((FLAT_PERIOD, Quantity("100")),),
            export=((FLAT_PERIOD, Quantity("100")),),
        )
        result = rate_version(version, determinants)
        assert result.subtotal.amount == Decimal("5.000000")

    def test_quality_of_the_result_follows_the_determinants(self):
        determinants = Determinants.flat(31, Quantity("100"), Quality.ESTIMATED)
        assert rate_version(flat_version(), determinants).quality is Quality.ESTIMATED

    def test_block_charges_use_the_days_of_the_span(self):
        version = TariffVersion(
            date(2026, 1, 1),
            (BlockEnergyCharge("EN", blocks=(Block(10, Rate("0.1")), Block(None, Rate("0.5"))), basis="day"),),
        )
        result = rate_version(version, Determinants.flat(30, Quantity("300")))
        assert len(result.charges) == 1
        assert result.charges[0].quantity.value == Decimal(300)


class TestRatePeriod:
    def test_two_spans_are_rated_and_merged(self):
        tariff = Tariff(
            "T",
            versions=(
                flat_version("0.10", end=date(2026, 1, 15)),
                flat_version("0.20", date(2026, 1, 15)),
            ),
        )
        spans = spans_for(tariff, date(2026, 1, 1), date(2026, 2, 1))
        determinants = [
            Determinants.flat(14, Quantity("100")),
            Determinants.flat(17, Quantity("100")),
        ]
        result = rate_period(spans, determinants)
        codes = [charge.code for charge in result.charges]
        assert codes.count("EN") == 2
        assert result.subtotal.amount == Decimal("61.000000")
        assert result.determinants.days == 31
        assert result.determinants.total_energy().value == Decimal(200)

    def test_only_the_last_minimum_applies(self):
        version = TariffVersion(
            date(2026, 1, 1),
            (EnergyCharge("EN", rate=Rate("0.1")), MinimumCharge("MIN", amount=Money("50"))),
            effective_to=date(2026, 1, 15),
        )
        later = TariffVersion(
            date(2026, 1, 15),
            (EnergyCharge("EN", rate=Rate("0.1")), MinimumCharge("MIN", amount=Money("50"))),
        )
        tariff = Tariff("T", versions=(version, later))
        spans = spans_for(tariff, date(2026, 1, 1), date(2026, 2, 1))
        determinants = [Determinants.flat(14, Quantity("100")), Determinants.flat(17, Quantity("100"))]
        result = rate_period(spans, determinants)
        assert result.subtotal.rounded().amount == Decimal("50.00")

    def test_the_number_of_determinants_must_match(self):
        tariff = Tariff("T", versions=(flat_version(),))
        spans = spans_for(tariff, date(2026, 1, 1), date(2026, 2, 1))
        with pytest.raises(RatingError):
            rate_period(spans, [])

    def test_rating_nothing_is_an_error(self):
        with pytest.raises(RatingError):
            rate_period([], [])


class TestRateChangeMidPeriod:
    """A tariff version change must not charge per-period items twice."""

    @staticmethod
    def split(component_for):  # noqa: ANN001, ANN205
        first = TariffVersion(date(2026, 1, 1), (component_for(),))
        second = TariffVersion(date(2026, 1, 16), (component_for(),))
        return [
            RateSpan(date(2026, 1, 1), date(2026, 1, 16), first, "T"),
            RateSpan(date(2026, 1, 16), date(2026, 2, 1), second, "T"),
        ]

    def test_demand_is_prorated_across_the_spans_not_charged_per_span(self):
        from shunt.engine.derive.demand import DemandResult

        peak = DemandResult(Decimal("100"), Decimal("100"))
        spans = self.split(lambda: DemandCharge("DEM", rate=Rate("10", per=Unit.KW)))
        result = rate_period(spans, [Determinants(days=15, overall_demand=peak), Determinants(days=16, overall_demand=peak)])
        assert result.subtotal.rounded().amount == Decimal("1000.00")
        assert [charge.amount.rounded().amount for charge in result.charges] == [
            Decimal("483.87"),
            Decimal("516.13"),
        ]
        assert "prorated to 15 days" in result.charges[0].detail[0]

    def test_a_period_block_allowance_is_shared_between_the_spans(self):
        blocks = (Block(Decimal("100"), Rate("0.10")), Block(None, Rate("0.30")))
        spans = self.split(lambda: BlockEnergyCharge("BLK", blocks=blocks))
        split = rate_period(
            spans, [Determinants.flat(15, Quantity("150")), Determinants.flat(16, Quantity("150"))]
        )
        whole = rate_version(
            TariffVersion(date(2026, 1, 1), (BlockEnergyCharge("BLK", blocks=blocks),)),
            Determinants.flat(31, Quantity("300")),
        )
        assert whole.subtotal.rounded().amount == Decimal("70.00")
        # Each span gets the allowance for its own share of the 31 days.
        assert split.subtotal.rounded().amount == Decimal("70.00")

    def test_a_single_span_is_rated_exactly_as_before(self):
        from shunt.engine.derive.demand import DemandResult

        version = TariffVersion(date(2026, 1, 1), (DemandCharge("DEM", rate=Rate("10", per=Unit.KW)),))
        result = rate_period(
            [RateSpan(date(2026, 1, 1), date(2026, 2, 1), version, "T")],
            [Determinants(days=31, overall_demand=DemandResult(Decimal("100"), Decimal("100")))],
        )
        assert result.subtotal.rounded().amount == Decimal("1000.00")
        assert result.charges[0].detail == ()

    def test_a_share_outside_the_period_is_refused(self):
        with pytest.raises(RatingError, match="share of the period"):
            rate_version(flat_version(), Determinants.flat(31, Quantity("1")), share=Decimal("1.5"))


class TestPerPeriodFixedCharge:
    """A standing charge stated per billing period is billed once per period."""

    @staticmethod
    def version(start=date(2026, 1, 1), rate="30"):  # noqa: ANN001, ANN205
        return TariffVersion(start, (FixedCharge("SC", rate=Rate(rate, per=Unit.NONE), basis="period"),))

    def bill(self, spans, days, **context):  # noqa: ANN001, ANN003, ANN201
        determinants = [Determinants.flat(count, Quantity("0")) for count in days]
        return rate_period(spans, determinants, RatingContext(**context)).subtotal.rounded().amount

    @pytest.mark.parametrize("days", [28, 30, 31])
    def test_a_whole_period_costs_the_charge_whatever_its_length(self, days):
        end = date(2026, 1, 1) + timedelta(days=days)
        spans = [RateSpan(date(2026, 1, 1), end, self.version(), "T")]
        assert self.bill(spans, [days], period_days=days) == Decimal("30.00")
        assert self.bill(spans, [days]) == Decimal("30.00")

    def test_a_rate_change_splits_the_charge_by_days(self):
        spans = [
            RateSpan(date(2026, 1, 1), date(2026, 1, 16), self.version(), "T"),
            RateSpan(date(2026, 1, 16), date(2026, 2, 1), self.version(date(2026, 1, 16), "31"), "T"),
        ]
        # 15/31 of 30 plus 16/31 of 31.
        assert self.bill(spans, [15, 16], period_days=31) == Decimal("30.52")

    @pytest.mark.parametrize(
        ("basis", "expected"),
        [
            (ProrationBasis.NONE, Decimal("30.00")),
            (ProrationBasis.NOMINAL_DAYS, Decimal("20.00")),
            (ProrationBasis.CALENDAR_DAYS, Decimal("19.35")),
            (ProrationBasis.BILLING_PERIOD, Decimal("19.35")),
        ],
    )
    def test_a_move_in_prorates_by_the_chosen_policy(self, basis, expected):
        spans = [RateSpan(date(2026, 1, 12), date(2026, 2, 1), self.version(), "T")]
        billed = self.bill(
            spans, [20], period_days=31, period_start=date(2026, 1, 1), proration_basis=basis
        )
        assert billed == expected

    def test_the_new_basis_parses_by_name(self):
        assert ProrationBasis.parse("billing-period") is ProrationBasis.BILLING_PERIOD
