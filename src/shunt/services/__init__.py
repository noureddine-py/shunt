"""Use cases: the engine run over a feed, the way a caller asks for it.

The engine packages each do one step — clean a series, rate a span, total an
invoice, reconcile a feeder.  A service puts the steps in order over a
:class:`~shunt.domain.feed.Feed` and is what the command line, a test or
another program calls:

* :mod:`.metering` — clean series for a channel or a site, one set of VEE rules;
* :mod:`.billing` — invoices for every agreement in a period;
* :mod:`.settlement` — a feeder reconciled against the sites behind it.
"""

from .billing import BillingOptions, BillingRun, bill_agreement, measurements_for, run_billing
from .metering import MeterReader, series_for_channel
from .settlement import SettlementOptions, connected_window, settle_feeder

__all__ = [
    "BillingOptions",
    "BillingRun",
    "MeterReader",
    "SettlementOptions",
    "bill_agreement",
    "connected_window",
    "measurements_for",
    "run_billing",
    "series_for_channel",
    "settle_feeder",
]
