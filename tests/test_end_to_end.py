"""The whole pipeline over the checked-in sample feed.

These are the tests that would notice a change in behaviour anywhere between
reading a CSV and printing an invoice, so the figures are written out in full
rather than recomputed from the engine.
"""

from datetime import date
from decimal import Decimal

import pytest

from shunt.core.config import EngineConfig, lookup_zone
from shunt.core.units import Quantity
from shunt.domain.enums import ChargeKind
from shunt.engine.analysis.coincidence import coincidence_report
from shunt.engine.billing.period import BillingPeriod
from shunt.engine.billing.rebill import rebill
from shunt.engine.billing.taxes import TaxRule, TaxTable
from shunt.engine.settlement.statement import build_statement
from shunt.report.invoice import render_invoice
from shunt.services.billing import BillingOptions, bill_agreement, run_billing

PERIOD = BillingPeriod(date(2026, 1, 1), date(2026, 1, 16))
OPTIONS = BillingOptions(config=EngineConfig(zone=lookup_zone("UTC")))


@pytest.fixture(scope="module")
def run(sample_feed):
    return run_billing(sample_feed, PERIOD, OPTIONS)


def invoice_for(run, agreement_id):
    for invoice in run.invoices:
        if invoice.agreement_id == agreement_id:
            return invoice
    raise AssertionError(f"no invoice for {agreement_id}")


class TestBillingRun:
    def test_every_agreement_is_billed(self, run):
        assert run.count == 5
        assert not run.skipped

    def test_the_run_total_is_stable(self, run):
        assert run.total().amount == Decimal("7775.67")

    def test_each_invoice_belongs_to_its_account(self, run):
        pairs = {invoice.agreement_id: invoice.account_id for invoice in run.invoices}
        assert pairs["AG-1001"] == "A-1001"
        assert pairs["AG-3001"] == "A-3001"

    def test_invoice_numbers_are_unique(self, run):
        numbers = [invoice.invoice_id for invoice in run.invoices]
        assert len(set(numbers)) == len(numbers)


class TestFlatTariff:
    def test_a_mid_period_rate_change_produces_two_energy_lines(self, run):
        invoice = invoice_for(run, "AG-1001")
        energy_lines = invoice.lines_of(ChargeKind.ENERGY)
        assert len(energy_lines) == 2
        assert [line.rate.value for line in energy_lines] == [Decimal("0.138500"), Decimal("0.146000")]

    def test_the_service_charge_is_split_across_the_versions(self, run):
        invoice = invoice_for(run, "AG-1001")
        fixed = invoice.lines_of(ChargeKind.FIXED)
        assert [line.quantity.value for line in fixed] == [Decimal(9), Decimal(6)]

    def test_the_days_add_up_to_the_period(self, run):
        invoice = invoice_for(run, "AG-1001")
        assert sum(line.quantity.value for line in invoice.lines_of(ChargeKind.FIXED)) == Decimal(15)


class TestTimeOfUse:
    def test_peak_and_off_peak_are_billed_separately(self, run):
        invoice = invoice_for(run, "AG-1002")
        codes = [line.code for line in invoice.lines_of(ChargeKind.ENERGY)]
        assert codes == ["ON", "OFF"]

    def test_peak_energy_is_a_minority_of_the_total(self, run):
        invoice = invoice_for(run, "AG-1002")
        peak = invoice.line("ON").quantity.value
        off = invoice.line("OFF").quantity.value
        assert peak < off
        assert (peak + off).quantize(Decimal("0.001")) == invoice.energy.value.quantize(Decimal("0.001"))

    def test_the_estimated_outage_marks_the_invoice(self, run):
        assert invoice_for(run, "AG-1002").is_estimated


class TestIndustrial:
    def test_the_bill_has_every_component_the_tariff_declares(self, run):
        invoice = invoice_for(run, "AG-3001")
        codes = {line.code for line in invoice.lines}
        assert {"SC", "ON", "MID", "OFF", "DEM", "EXP"} <= codes

    def test_demand_is_billed_on_the_measured_peak(self, run):
        invoice = invoice_for(run, "AG-3001")
        demand = invoice.line("DEM")
        assert demand.quantity.unit.symbol == "kW"
        assert demand.quantity.value > Decimal(150)

    def test_the_export_credit_reduces_the_bill(self, run):
        invoice = invoice_for(run, "AG-3001")
        credit = invoice.line("EXP")
        assert credit.is_credit
        assert credit.signed_amount.is_negative

    def test_the_industrial_bill_dominates_the_run(self, run):
        invoice = invoice_for(run, "AG-3001")
        assert invoice.total.amount > run.total().amount * Decimal("0.8")


class TestRegisterOnlySite:
    def test_a_monthly_read_is_prorated_across_the_period(self, run):
        invoice = invoice_for(run, "AG-4001")
        # 745 kWh across the 31 days of January, billed for 15 of them.
        assert invoice.energy.value.quantize(Decimal("0.1")) == Decimal("360.5")
        assert invoice.is_estimated


class TestTaxAndRebill:
    def test_tax_is_charged_on_the_whole_bill(self, sample_feed):
        options = BillingOptions(
            config=OPTIONS.config, taxes=TaxTable([TaxRule("VAT", percent="8", tax_zone="CITY")])
        )
        agreement = sample_feed.reference.agreements.require("AG-1001")
        invoice = bill_agreement(sample_feed, agreement, PERIOD, options)
        assert invoice.tax_total.amount == (invoice.net_total * Decimal("0.08")).rounded().amount

    def test_a_rebill_at_a_different_tax_rate_produces_an_adjustment(self, sample_feed):
        agreement = sample_feed.reference.agreements.require("AG-1001")
        original = bill_agreement(sample_feed, agreement, PERIOD, OPTIONS)
        options = BillingOptions(
            config=OPTIONS.config, taxes=TaxTable([TaxRule("VAT", percent="8", tax_zone="CITY")])
        )
        corrected = bill_agreement(sample_feed, agreement, PERIOD, options)
        result = rebill(original, corrected)
        assert result.is_material and not result.favours_customer
        adjustment = result.adjustment()
        assert adjustment.reference == original.invoice_id


class TestSettlementFromBilling:
    def test_the_sites_on_a_feeder_reconcile_against_a_delivered_total(self, sample_feed):
        zone = OPTIONS.config.zone
        totals = {}
        for site in sample_feed.reference.sites:
            if site.feeder_id != "F-01":
                continue
            channels = [c for c in sample_feed.reference.channels_for_site(site.site_id) if c.is_interval]
            if not channels:
                continue
            from shunt.services.metering import series_for_channel

            records = sample_feed.intervals_by_channel()
            series = series_for_channel(
                records, channels[0], zone.day_start(PERIOD.start_on), zone.day_start(PERIOD.end_on)
            )
            totals[site.site_id] = series.billable_total()
        assert set(totals) == {"S-1001", "S-1002", "S-2001"}
        delivered = Quantity(sum(quantity.value for quantity in totals.values()) * Decimal("1.02"))
        statement = build_statement(
            "F-01", PERIOD.start_on, PERIOD.end_on, delivered, totals, tolerance="0.03"
        )
        assert statement.is_publishable
        assert statement.residual.value > 0


class TestReportOutput:
    def test_an_invoice_renders_with_every_section(self, run):
        text = render_invoice(invoice_for(run, "AG-3001"))
        assert "Invoice" in text and "Net" in text and "Total" in text
        assert "Billing demand" in text

    def test_the_system_peak_across_the_feeder_is_found(self, sample_feed):
        from shunt.services.metering import series_for_channel

        zone = OPTIONS.config.zone
        records = sample_feed.intervals_by_channel()
        series_by_site = {}
        for site_id, meter_id in (("S-1001", "M-1001"), ("S-1002", "M-1002")):
            channel = sample_feed.reference.meters.require(meter_id).channel("1")
            series_by_site[site_id] = series_for_channel(
                records, channel, zone.day_start(PERIOD.start_on), zone.day_start(PERIOD.end_on)
            )
        report = coincidence_report(series_by_site, 60)
        assert report.peak_at is not None
        assert report.diversity_factor >= Decimal(1)
