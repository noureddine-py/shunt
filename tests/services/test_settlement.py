"""Settling a feeder as a program would: no command line."""

from __future__ import annotations

from datetime import date

import pytest

from shunt.core.errors import SettlementError
from shunt.core.units import Quantity
from shunt.domain.site import Site
from shunt.services.settlement import SettlementOptions, connected_window, settle_feeder

JAN_1, JAN_16 = date(2026, 1, 1), date(2026, 1, 16)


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
