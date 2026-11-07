"""Measuring, determining and billing an agreement end to end."""

from datetime import date
from decimal import Decimal

import pytest

from shunt.core.config import EngineConfig, lookup_zone
from shunt.core.errors import BillingError, RatingError
from shunt.core.units import Quantity
from shunt.domain.calendar import FLAT_PERIOD, flat_calendar
from shunt.domain.quality import Quality
from shunt.engine.billing.determinants import (
    SiteMeasurements,
    demand_window,
    determinants_by_rate_span,
    determinants_from_series,
    determinants_from_spans,
    flat_determinants,
)
from shunt.engine.billing.period import BillingPeriod
from shunt.engine.billing.taxes import TaxRule, TaxTable
from shunt.engine.tariff.schedule import RateSpan
from shunt.services.billing import BillingOptions, bill_agreement, measurements_for, run_billing
from tests.builders import interval_rows, minimal_feed, series, two_period_calendar

PERIOD = BillingPeriod(date(2026, 1, 1), date(2026, 1, 3))
UTC_OPTIONS = BillingOptions(config=EngineConfig(zone=lookup_zone("UTC")))


def feed_with_data(count=48, value=2.0, **overrides):
    return minimal_feed(intervals=interval_rows(count, value), **overrides)


class TestDeterminants:
    def test_the_demand_window_widens_to_the_resolution(self):
        built = series([1, 2], resolution=60)
        assert demand_window(built, 30) == 60
        assert demand_window(built, 90) == 120
        assert demand_window(built, 120) == 120

    def test_interval_measurements_split_across_periods(self, utc_zone):
        measurements = SiteMeasurements(import_energy=series([1] * 24))
        determinants = determinants_from_series(measurements, two_period_calendar(), utc_zone, 1)
        assert determinants.energy_for("PEAK").value == Decimal(8)
        assert determinants.overall_demand is not None

    def test_demand_can_be_left_out(self, utc_zone):
        measurements = SiteMeasurements(import_energy=series([1] * 24))
        determinants = determinants_from_series(measurements, flat_calendar(), utc_zone, 1, include_demand=False)
        assert determinants.overall_demand is None

    def test_interval_determinants_need_interval_data(self, utc_zone):
        with pytest.raises(RatingError):
            determinants_from_series(SiteMeasurements(), flat_calendar(), utc_zone, 1)

    def test_register_determinants_are_flat_and_prorated(self):
        from shunt.engine.derive.consumption import spans_from_reads
        from shunt.ingest.parties import parse_channels
        from shunt.ingest.readings import parse_reads

        channel = parse_channels("meter_id,channel_id\nM-1,1\n")[0]
        reads = parse_reads(
            "meter_id,channel_id,read_on,register\nM-1,1,2026-01-01,0\nM-1,1,2026-01-31,300\n"
        )
        spans = spans_from_reads(reads, channel)
        determinants = determinants_from_spans(spans, date(2026, 1, 1), date(2026, 1, 11))
        assert determinants.energy_for(FLAT_PERIOD).value == Decimal(100)
        assert determinants.quality is Quality.ESTIMATED

    def test_each_rate_span_gets_its_own_determinants(self, utc_zone):
        from shunt.core.money import Rate
        from shunt.domain.tariff import EnergyCharge, TariffVersion

        version = TariffVersion(date(2026, 1, 1), (EnergyCharge("EN", rate=Rate("0.1")),))
        spans = (
            RateSpan(date(2026, 1, 1), date(2026, 1, 2), version, "T"),
            RateSpan(date(2026, 1, 2), date(2026, 1, 3), version, "T"),
        )
        measurements = SiteMeasurements(import_energy=series([2] * 48))
        determinants = determinants_by_rate_span(measurements, spans, flat_calendar(), utc_zone)
        assert [item.total_energy().value for item in determinants] == [Decimal(48), Decimal(48)]

    def test_flat_determinants_helper(self):
        determinants = flat_determinants(30, Quantity("100"))
        assert determinants.energy_for(FLAT_PERIOD).value == Decimal(100)


class TestMeasurements:
    def test_interval_channels_are_cleaned_and_summed(self):
        feed = feed_with_data()
        agreement = feed.reference.agreements.require("AG-1")
        measurements = measurements_for(feed, agreement, PERIOD, UTC_OPTIONS)
        assert measurements.has_interval_data
        assert measurements.import_energy.billable_total().value == Decimal(96)

    def test_a_site_with_no_channels_is_an_error(self):
        feed = minimal_feed(channels="meter_id,channel_id,resolution_minutes\n")
        agreement = feed.reference.agreements.require("AG-1")
        with pytest.raises(BillingError):
            measurements_for(feed, agreement, PERIOD, UTC_OPTIONS)

    def test_incomplete_data_is_reported(self):
        feed = feed_with_data(count=24)
        agreement = feed.reference.agreements.require("AG-1")
        from shunt.core.diagnostics import DiagnosticLog

        log = DiagnosticLog()
        measurements_for(feed, agreement, PERIOD, UTC_OPTIONS, log)
        assert "billing.incomplete_data" in log.by_code()


class TestBillAgreement:
    def test_a_flat_bill_has_a_service_and_an_energy_line(self):
        feed = feed_with_data()
        agreement = feed.reference.agreements.require("AG-1")
        invoice = bill_agreement(feed, agreement, PERIOD, UTC_OPTIONS)
        assert [line.code for line in invoice.lines] == ["SC", "EN"]
        assert invoice.total.amount == Decimal("15.20")

    def test_taxes_are_added_when_a_table_is_given(self):
        feed = feed_with_data()
        agreement = feed.reference.agreements.require("AG-1")
        options = BillingOptions(
            config=UTC_OPTIONS.config, taxes=TaxTable([TaxRule("VAT", percent="10")])
        )
        invoice = bill_agreement(feed, agreement, PERIOD, options)
        assert invoice.tax_total.amount == Decimal("1.52")

    def test_an_agreement_outside_the_period_cannot_be_billed(self):
        feed = feed_with_data(
            agreements=(
                "agreement_id,account_id,site_id,tariff_code,start_on\n"
                "AG-1,A-1,S-1,FLAT,2027-01-01\n"
            )
        )
        agreement = feed.reference.agreements.require("AG-1")
        with pytest.raises(BillingError):
            bill_agreement(feed, agreement, PERIOD, UTC_OPTIONS)

    def test_a_time_of_use_tariff_cannot_be_rated_from_register_reads(self):
        feed = minimal_feed(
            channels="meter_id,channel_id,resolution_minutes\nM-1,1,\n",
            reads="meter_id,channel_id,read_on,register\nM-1,1,2026-01-01,0\nM-1,1,2026-02-01,100\n",
            tariffs=(
                "tariff_code,effective_from,calendar_code,component_code,component_kind,rate,tou_period\n"
                "FLAT,2020-01-01,TOU,ON,energy,0.20,PEAK\n"
            ),
            calendars=(
                "calendar_code,season,season_start,season_end,day_type,period,period_kind,start_time,end_time\n"
                "TOU,ALL,01-01,12-31,weekday,PEAK,on_peak,00:00,24:00\n"
            ),
        )
        agreement = feed.reference.agreements.require("AG-1")
        with pytest.raises(RatingError):
            bill_agreement(feed, agreement, PERIOD, UTC_OPTIONS)

    def test_register_reads_bill_a_flat_tariff(self):
        feed = minimal_feed(
            channels="meter_id,channel_id,resolution_minutes\nM-1,1,\n",
            reads="meter_id,channel_id,read_on,register\nM-1,1,2026-01-01,0\nM-1,1,2026-02-01,310\n",
        )
        agreement = feed.reference.agreements.require("AG-1")
        invoice = bill_agreement(feed, agreement, PERIOD, UTC_OPTIONS)
        assert invoice.is_estimated
        assert invoice.energy.value == Decimal(20)


class TestRunBilling:
    def test_every_agreement_in_the_period_is_billed(self):
        feed = feed_with_data()
        run = run_billing(feed, PERIOD, UTC_OPTIONS)
        assert run.count == 1
        assert run.total().amount == Decimal("15.20")
        assert "1 invoices" in run.describe()

    def test_failures_are_collected_rather_than_raised(self):
        feed = minimal_feed(channels="meter_id,channel_id,resolution_minutes\n")
        run = run_billing(feed, PERIOD, UTC_OPTIONS)
        assert run.count == 0 and len(run.skipped) == 1
        assert "billing.failed" in run.diagnostics.by_code()

    def test_agreements_outside_the_period_are_ignored(self):
        feed = feed_with_data(
            agreements=(
                "agreement_id,account_id,site_id,tariff_code,start_on\n"
                "AG-1,A-1,S-1,FLAT,2027-01-01\n"
            )
        )
        run = run_billing(feed, PERIOD, UTC_OPTIONS)
        assert run.count == 0 and not run.skipped

    def test_estimated_invoices_raise_a_diagnostic(self):
        feed = feed_with_data(count=24)
        run = run_billing(feed, PERIOD, UTC_OPTIONS)
        assert "billing.estimated" in run.diagnostics.by_code()
