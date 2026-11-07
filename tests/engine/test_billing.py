"""Periods, charge lines, taxes, adjustments and invoices."""

from datetime import date
from decimal import Decimal

import pytest

from shunt.core.errors import BillingError
from shunt.core.money import Money, Rate
from shunt.core.units import Quantity
from shunt.domain.account import Account, BillingCycle
from shunt.domain.enums import AdjustmentReason, ChargeKind, CycleKind
from shunt.domain.quality import Quality
from shunt.engine.billing.adjustments import Adjustment, AdjustmentSet, adjustment_lines
from shunt.engine.billing.charges import (
    ChargeLine,
    energy_quantity,
    group_by_kind,
    lines_from_charges,
    subtotal_by_period,
    taxable_base,
    total_of,
)
from shunt.engine.billing.invoice import Invoice, InvoiceBuilder, combined_total, invoice_number
from shunt.engine.billing.period import (
    BillingPeriod,
    generate_periods,
    period_containing,
    periods_between,
)
from shunt.engine.billing.rebill import cancel_and_rebill, rebill
from shunt.engine.billing.taxes import TaxRule, TaxTable, apply_taxes
from shunt.engine.tariff.components import RatedCharge

PERIOD = BillingPeriod(date(2026, 1, 1), date(2026, 2, 1))


def charge(code="EN", amount="100", kind=ChargeKind.ENERGY, quality=Quality.ACTUAL):
    return RatedCharge(
        code,
        kind,
        Money(amount),
        description=code,
        quantity=Quantity("1000"),
        rate=Rate("0.1"),
        quality=quality,
    )


class TestPeriod:
    def test_a_period_is_half_open(self):
        assert PERIOD.days == 31
        assert PERIOD.contains(date(2026, 1, 31))
        assert not PERIOD.contains(date(2026, 2, 1))
        assert PERIOD.last_day == date(2026, 1, 31)

    def test_an_empty_period_is_refused(self):
        with pytest.raises(BillingError):
            BillingPeriod(date(2026, 2, 1), date(2026, 1, 1))

    def test_monthly_periods_follow_the_anchor(self):
        cycle = BillingCycle("M15", CycleKind.MONTHLY, anchor_day=15)
        period = period_containing(cycle, date(2026, 3, 3))
        assert period.start_on == date(2026, 2, 15) and period.end_on == date(2026, 3, 15)

    def test_quarterly_periods_are_three_months_long(self):
        cycle = BillingCycle("Q", CycleKind.QUARTERLY, anchor_day=1)
        periods = generate_periods(cycle, date(2026, 1, 1), 2)
        assert periods[0].end_on == date(2026, 4, 1)
        assert periods[1].end_on == date(2026, 7, 1)

    def test_fixed_day_periods_count_days(self):
        cycle = BillingCycle("D28", CycleKind.FIXED_DAYS, length_days=28)
        periods = generate_periods(cycle, date(2026, 1, 1), 3)
        assert [period.days for period in periods] == [28, 28, 28]
        assert periods[2].start_on == date(2026, 2, 26)

    def test_periods_between_covers_the_range(self):
        cycle = BillingCycle("M1", CycleKind.MONTHLY, anchor_day=1)
        periods = periods_between(cycle, date(2026, 1, 15), date(2026, 3, 10))
        assert [period.start_on for period in periods] == [
            date(2026, 1, 1),
            date(2026, 2, 1),
            date(2026, 3, 1),
        ]

    def test_clipping_and_overlap(self):
        other = BillingPeriod(date(2026, 1, 15), date(2026, 3, 1))
        assert PERIOD.overlaps(other)
        clipped = PERIOD.clipped_to(date(2026, 1, 10), date(2026, 1, 20))
        assert clipped is not None and clipped.days == 10
        assert PERIOD.clipped_to(date(2027, 1, 1), date(2027, 2, 1)) is None
        assert PERIOD.days_in_common(date(2026, 1, 20), date(2026, 2, 20)) == 12

    def test_a_fixed_day_cycle_has_no_calendar_anchor(self):
        cycle = BillingCycle("D28", CycleKind.FIXED_DAYS, length_days=28)
        with pytest.raises(BillingError):
            period_containing(cycle, date(2026, 1, 5))

    def test_generate_needs_a_positive_count(self):
        with pytest.raises(BillingError):
            generate_periods(BillingCycle("M"), date(2026, 1, 1), 0)


class TestCharges:
    def test_lines_are_numbered_and_rounded(self):
        lines = lines_from_charges([charge(amount="1.005"), charge("SC", "2.5", ChargeKind.FIXED)])
        assert [line.sequence for line in lines] == [1, 2]
        assert lines[0].amount.amount == Decimal("1.00")

    def test_credits_subtract_from_the_total(self):
        lines = lines_from_charges([charge(), charge("FIT", "20", ChargeKind.CREDIT)])
        assert total_of(lines).amount == Decimal("80.00")

    def test_lines_in_two_currencies_are_refused(self):
        line = ChargeLine(1, "X", ChargeKind.ENERGY, "x", Money("1", "EUR"))
        with pytest.raises(BillingError):
            total_of([line], "USD")

    def test_grouping_and_subtotals(self):
        lines = lines_from_charges(
            [charge(), charge("SC", "10", ChargeKind.FIXED), charge("TAX", "5", ChargeKind.TAX)]
        )
        grouped = group_by_kind(lines)
        assert set(grouped) == {ChargeKind.ENERGY, ChargeKind.FIXED, ChargeKind.TAX}
        assert taxable_base(lines).amount == Decimal("110.00")
        assert energy_quantity(lines) == Decimal(1000)

    def test_subtotals_by_period_use_an_empty_key_for_none(self):
        totals = subtotal_by_period(lines_from_charges([charge()]))
        assert totals[""].amount == Decimal("100.00")

    def test_estimated_lines_are_flagged(self):
        line = lines_from_charges([charge(quality=Quality.ESTIMATED)])[0]
        assert line.is_estimated
        assert not lines_from_charges([charge()])[0].is_estimated


class TestTaxes:
    def test_a_percentage_tax_is_charged_on_the_taxable_base(self):
        lines = lines_from_charges([charge()])
        outcome = apply_taxes(lines, TaxTable([TaxRule("VAT", percent="10")]), "DEFAULT", date(2026, 1, 1))
        assert outcome.total.amount == Decimal("10.00")

    def test_a_compound_tax_falls_on_the_earlier_taxes(self):
        table = TaxTable([TaxRule("STATE", percent="5"), TaxRule("CITY", percent="2", compound=True)])
        outcome = apply_taxes(lines_from_charges([charge()]), table, "DEFAULT", date(2026, 1, 1))
        assert [line.amount.amount for line in outcome.lines] == [Decimal("5.00"), Decimal("2.10")]

    def test_a_per_unit_tax_needs_an_energy_figure(self):
        table = TaxTable([TaxRule("LEVY", per_kwh="0.001")])
        with pytest.raises(BillingError):
            apply_taxes(lines_from_charges([charge()]), table, "DEFAULT", date(2026, 1, 1))
        outcome = apply_taxes(
            lines_from_charges([charge()]), table, "DEFAULT", date(2026, 1, 1), energy_kwh=Decimal(1000)
        )
        assert outcome.total.amount == Decimal("1.00")

    def test_rules_are_scoped_by_zone_and_date(self):
        table = TaxTable(
            [
                TaxRule("CITY", percent="3", tax_zone="CITY"),
                TaxRule("OLD", percent="9", effective_to=date(2026, 1, 1)),
            ]
        )
        assert len(table.rules_for("CITY", date(2026, 1, 5))) == 1
        assert table.rules_for("COUNTY", date(2026, 1, 5)) == ()

    def test_a_rule_is_a_percentage_or_a_unit_rate_but_not_both(self):
        with pytest.raises(BillingError):
            TaxRule("BAD", percent="1", per_kwh="1")
        with pytest.raises(BillingError):
            TaxRule("BAD")

    def test_only_a_percentage_rule_may_compound(self):
        with pytest.raises(BillingError):
            TaxRule("BAD", per_kwh="1", compound=True)


class TestAdjustments:
    def test_adjustments_become_numbered_lines(self):
        items = [Adjustment("ADJ", Money("-15"), AdjustmentReason.GOODWILL)]
        lines = adjustment_lines(items)
        assert lines[0].kind is ChargeKind.ADJUSTMENT
        assert lines[0].amount.amount == Decimal("-15.00")

    def test_a_mismatched_currency_is_refused(self):
        with pytest.raises(BillingError):
            adjustment_lines([Adjustment("ADJ", Money("1", "EUR"))], currency="USD")

    def test_the_set_filters_by_account_and_date(self):
        items = AdjustmentSet(
            [
                Adjustment("A", Money("1"), account_id="A-1", applies_on=date(2026, 1, 5)),
                Adjustment("B", Money("2"), account_id="A-2", applies_on=date(2026, 3, 5)),
            ]
        )
        assert len(items.for_account("A-1")) == 1
        assert len(items.between(date(2026, 1, 1), date(2026, 2, 1))) == 1
        assert items.total().amount == Decimal(3)

    def test_customer_favourable_reasons(self):
        assert AdjustmentReason.GOODWILL.is_customer_favourable
        assert not AdjustmentReason.LATE_PAYMENT.is_customer_favourable


class TestInvoice:
    def test_the_builder_numbers_and_totals(self):
        account = Account("A-1", currency="USD")
        builder = InvoiceBuilder(account, PERIOD).for_agreement("AG-1", "S-1", "T-1")
        builder.add_rated([charge(), charge("SC", "10", ChargeKind.FIXED)])
        builder.add_taxes(TaxTable([TaxRule("VAT", percent="10")]), "DEFAULT")
        invoice = builder.build()
        assert invoice.line_count == 3
        assert invoice.net_total.amount == Decimal("110.00")
        assert invoice.tax_total.amount == Decimal("11.00")
        assert invoice.total.amount == Decimal("121.00")

    def test_taxes_may_only_be_applied_once(self):
        builder = InvoiceBuilder("A-1", PERIOD).add_rated([charge()])
        builder.add_taxes(TaxTable([TaxRule("VAT", percent="10")]), "DEFAULT")
        with pytest.raises(BillingError):
            builder.add_taxes(TaxTable([TaxRule("VAT", percent="10")]), "DEFAULT")

    def test_an_empty_invoice_is_refused(self):
        with pytest.raises(BillingError):
            InvoiceBuilder("A-1", PERIOD).build()

    def test_invoice_numbers_are_stable(self):
        assert invoice_number("INV", "a-1", PERIOD, 2) == "INV-A-1-20260101-002"

    def test_estimated_data_marks_the_invoice(self):
        builder = InvoiceBuilder("A-1", PERIOD).add_rated([charge(quality=Quality.ESTIMATED)])
        assert builder.build().is_estimated

    def test_fingerprint_changes_with_the_figures(self):
        first = InvoiceBuilder("A-1", PERIOD).add_rated([charge()]).build()
        second = InvoiceBuilder("A-1", PERIOD).add_rated([charge(amount="101")]).build()
        assert first.fingerprint() != second.fingerprint()

    def test_notes_and_lookup(self):
        invoice = InvoiceBuilder("A-1", PERIOD).add_rated([charge()]).build().with_notes("checked")
        assert invoice.notes == ("checked",)
        assert invoice.line("en") is not None
        assert invoice.line("nope") is None
        assert len(invoice.lines_of(ChargeKind.ENERGY)) == 1

    def test_duplicate_line_numbers_are_refused(self):
        line = ChargeLine(1, "A", ChargeKind.ENERGY, "a", Money("1"))
        with pytest.raises(BillingError):
            Invoice("INV-1", "A-1", PERIOD, (line, line))

    def test_combined_total_adds_invoices(self):
        first = InvoiceBuilder("A-1", PERIOD).add_rated([charge()]).build()
        second = InvoiceBuilder("A-2", PERIOD).add_rated([charge(amount="50")]).build()
        assert combined_total([first, second]).amount == Decimal("150.00")


class TestRebill:
    def _pair(self):
        original = InvoiceBuilder("A-1", PERIOD).add_rated([charge(amount="100")]).build()
        corrected = InvoiceBuilder("A-1", PERIOD).add_rated([charge(amount="120")]).build()
        return original, corrected

    def test_the_difference_becomes_an_adjustment(self):
        original, corrected = self._pair()
        result = rebill(original, corrected)
        assert result.difference.amount == Decimal("20.00")
        assert result.is_material and not result.favours_customer
        adjustment = result.adjustment()
        assert adjustment is not None and adjustment.reference == original.invoice_id

    def test_no_difference_produces_no_adjustment(self):
        original, _ = self._pair()
        assert rebill(original, original).adjustment() is None

    def test_a_rebill_must_be_the_same_account_and_period(self):
        original, corrected = self._pair()
        other = InvoiceBuilder("A-2", PERIOD).add_rated([charge()]).build()
        with pytest.raises(BillingError):
            rebill(original, other)

    def test_cancel_and_rebill_produces_two_lines(self):
        original, corrected = self._pair()
        reversal, recharge = cancel_and_rebill(original, corrected)
        assert reversal.amount.amount == Decimal("-100.00")
        assert recharge.amount.amount == Decimal("120.00")


class TestTaxBases:
    def test_a_scoped_levy_is_charged_only_on_the_lines_it_names(self):
        lines = (
            ChargeLine(1, "FIX", ChargeKind.FIXED, "fixed", Money(Decimal("100"), "USD")),
            ChargeLine(2, "NRG", ChargeKind.ENERGY, "energy", Money(Decimal("200"), "USD")),
        )
        table = TaxTable(
            [
                TaxRule("VAT", percent="10"),
                TaxRule("LEVY", percent="5", applies_to=(ChargeKind.ENERGY,)),
            ]
        )
        outcome = apply_taxes(lines, table, "DEFAULT", date(2026, 1, 1))
        amounts = {line.code: line.amount.amount for line in outcome.lines}
        assert amounts == {"VAT": Decimal("30.00"), "LEVY": Decimal("10.00")}
        assert outcome.base.amount == Decimal("300.00")

    def test_a_compound_tax_adds_earlier_taxes_to_its_own_base(self):
        lines = (
            ChargeLine(1, "FIX", ChargeKind.FIXED, "fixed", Money(Decimal("100"), "USD")),
            ChargeLine(2, "NRG", ChargeKind.ENERGY, "energy", Money(Decimal("200"), "USD")),
        )
        table = TaxTable(
            [
                TaxRule("STATE", percent="10", applies_to=(ChargeKind.ENERGY,)),
                TaxRule("CITY", percent="10", applies_to=(ChargeKind.ENERGY,), compound=True),
            ]
        )
        outcome = apply_taxes(lines, table, "DEFAULT", date(2026, 1, 1))
        amounts = {line.code: line.amount.amount for line in outcome.lines}
        assert amounts == {"STATE": Decimal("20.00"), "CITY": Decimal("22.00")}


class TestAdjustmentTaxes:
    def build(self, *adjustments):  # noqa: ANN002, ANN201
        builder = InvoiceBuilder("A-1", PERIOD).add_rated([charge()])
        builder.add_adjustments(list(adjustments))
        builder.add_taxes(TaxTable([TaxRule("VAT", percent="10")]), "DEFAULT")
        return builder.build()

    def test_a_rebill_adjustment_is_not_taxed_a_second_time(self):
        plain = self.build()
        adjusted = self.build(Adjustment("REBILL", Money("11.00")))
        tax = [line.amount for line in adjusted.lines if line.kind is ChargeKind.TAX]
        assert tax == [line.amount for line in plain.lines if line.kind is ChargeKind.TAX]
        assert adjusted.total - plain.total == Money("11.00")

    def test_an_adjustment_marked_taxable_is_taxed(self):
        plain = self.build()
        adjusted = self.build(Adjustment("LATE", Money("10.00"), reason=AdjustmentReason.LATE_PAYMENT, taxable=True))
        assert adjusted.total - plain.total == Money("11.00")

    def test_renumbering_a_line_keeps_its_exemption(self):
        line = adjustment_lines([Adjustment("REBILL", Money("1"))])[0]
        assert line.tax_exempt and not line.with_sequence(9).is_taxable
