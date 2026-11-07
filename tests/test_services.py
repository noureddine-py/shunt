"""The use cases, driven as a program would drive them: no command line."""

from __future__ import annotations

from datetime import date

import pytest

from shunt.core.config import DEFAULT_CONFIG
from shunt.core.errors import SettlementError
from shunt.core.units import Quantity
from shunt.domain.site import Site
from shunt.engine.billing.period import BillingPeriod
from shunt.engine.vee.estimate import EstimationPolicy
from shunt.engine.vee.pipeline import VeeSettings
from shunt.services.billing import BillingOptions, measurements_for
from shunt.services.metering import MeterReader
from shunt.services.settlement import SettlementOptions, connected_window, settle_feeder

JAN_1, JAN_16 = date(2026, 1, 1), date(2026, 1, 16)


def reader_for(feed):
    return MeterReader(feed, DEFAULT_CONFIG.zone, VeeSettings(estimation=EstimationPolicy(zone=DEFAULT_CONFIG.zone)))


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


class TestSettleFeeder:
    def test_a_feeder_settles_without_the_command_line(self, sample_feed):
        statement = settle_feeder(sample_feed, "F-01", JAN_1, JAN_16, Quantity("1600"))
        assert statement.feeder_id == "F-01"
        assert statement.statement_id == "SET-F-01-20260101"
        assert {share.site_id for share in statement.allocation.shares} == {"S-1001", "S-1002", "S-2001"}

    def test_a_site_with_no_interval_data_is_a_gap_not_a_failure(self, sample_feed):
        statement = settle_feeder(sample_feed, "F-02", JAN_1, JAN_16, Quantity("21000"))
        assert ("S-4001", "no interval data; not accounted for") in statement.data_gaps
        assert not statement.is_publishable

    def test_the_tolerance_comes_from_the_options(self, sample_feed):
        strict = settle_feeder(
            sample_feed, "F-01", JAN_1, JAN_16, Quantity("1600"), SettlementOptions(tolerance="0")
        )
        assert strict.reconciliation.tolerance == 0

    def test_an_unknown_feeder_is_refused(self, sample_feed):
        with pytest.raises(SettlementError, match="no sites"):
            settle_feeder(sample_feed, "F-99", JAN_1, JAN_16, Quantity("10"))

    def test_a_feeder_whose_sites_have_no_interval_data_is_refused(self, sample_feed):
        with pytest.raises(SettlementError, match="no site behind this feeder"):
            settle_feeder(sample_feed, "F-02", date(2010, 1, 1), date(2010, 2, 1), Quantity("10"))


class TestConnectedWindow:
    def site(self, connected_on=None, disconnected_on=None):
        return Site("S-1", "Test", connected_on=connected_on, disconnected_on=disconnected_on)

    def test_a_site_connected_throughout_is_measured_over_the_whole_period(self):
        assert connected_window(self.site(), JAN_1, JAN_16) == (JAN_1, JAN_16)

    def test_a_site_connected_mid_period_is_measured_from_its_connection(self):
        assert connected_window(self.site(date(2026, 1, 5)), JAN_1, JAN_16) == (date(2026, 1, 5), JAN_16)

    def test_a_site_disconnected_mid_period_is_measured_until_it_left(self):
        window = connected_window(self.site(disconnected_on=date(2026, 1, 9)), JAN_1, JAN_16)
        assert window == (JAN_1, date(2026, 1, 9))

    def test_a_site_not_connected_in_the_period_has_no_window(self):
        assert connected_window(self.site(date(2026, 2, 1)), JAN_1, JAN_16) is None
