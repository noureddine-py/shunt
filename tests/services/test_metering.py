"""MeterReader: one way from a feed's records to a clean series."""

from __future__ import annotations

from datetime import date

from shunt.core.config import DEFAULT_CONFIG
from shunt.engine.billing.period import BillingPeriod
from shunt.engine.vee.estimate import EstimationPolicy
from shunt.engine.vee.pipeline import VeeSettings
from shunt.services.billing import BillingOptions, measurements_for
from shunt.services.metering import MeterReader

JAN_1, JAN_16 = date(2026, 1, 1), date(2026, 1, 16)


def reader_for(feed):
    zone = DEFAULT_CONFIG.zone
    return MeterReader(feed, zone, VeeSettings(estimation=EstimationPolicy(zone=zone)))


class TestMeterReader:
    def test_billing_and_the_reader_clean_a_site_the_same_way(self, sample_feed):
        # The reason the reader exists: a bill and the operator's view of the
        # same channel must come from one VEE run, not two that might differ.
        reader = reader_for(sample_feed)
        agreement = sample_feed.reference.agreements.require("AG-3001")
        options = BillingOptions(vee=reader.vee)
        billed = measurements_for(sample_feed, agreement, BillingPeriod(JAN_1, JAN_16), options)
        shown = reader.site_imports("S-3001", JAN_1, JAN_16)
        assert shown is not None and billed.import_energy is not None
        assert shown.billable_total() == billed.import_energy.billable_total()
        assert shown.qualities == billed.import_energy.qualities

    def test_a_site_read_only_by_register_has_no_interval_series(self, sample_feed):
        assert reader_for(sample_feed).site_imports("S-4001", JAN_1, JAN_16) is None

    def test_a_raw_series_is_left_as_the_meter_sent_it(self, sample_feed):
        reader = reader_for(sample_feed)
        channel = sample_feed.reference.meters.require("M-1002").channels[0]
        raw = reader.series(channel, JAN_1, JAN_16, clean=False)
        assert raw.values == reader.outcome(channel, JAN_1, JAN_16).raw.values

    def test_each_channel_is_cleaned_with_its_own_settings(self, sample_feed):
        reader = reader_for(sample_feed)
        channel = sample_feed.reference.meters.require("M-1002").channels[0]
        assert reader.settings_for(channel).validation.channel is channel
        assert reader.vee.validation.channel is None
