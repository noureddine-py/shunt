"""shunt — a dependency-free metering, tariff, billing and settlement engine.

The names exported here are the supported way in; the packages behind them
may be reorganised, these will not be without a deprecation::

    from datetime import date
    from shunt import BillingPeriod, DirectorySource, load_feed, run_billing

    feed = load_feed(DirectorySource("examples/sample_utility"))
    run = run_billing(feed, BillingPeriod(date(2026, 1, 1), date(2026, 2, 1)))

The package is layered; each layer only knows about the ones above it here:

``core``
    errors, quantities, money, time, identifiers, diagnostics, configuration;
``domain``
    sites, meters, tariffs, calendars, readings, and the :class:`Feed`;
``engine``
    the computations — series, VEE, derivation, rating, billing,
    settlement, analysis — none of which does IO;
``services``
    the use cases, run over a feed: measure, bill, settle;
``ingest`` / ``report`` / ``cli``
    files in, text out, and the command line.
"""

from shunt.core.config import DEFAULT_CONFIG, EngineConfig, lookup_zone
from shunt.core.errors import (
    BillingError,
    CliError,
    ConfigError,
    DataError,
    IngestError,
    MeterError,
    RatingError,
    SettlementError,
    ShuntError,
    TariffError,
    ValidationError,
)
from shunt.core.money import Money, Rate
from shunt.core.units import Quantity, Unit
from shunt.domain.feed import Feed
from shunt.engine.billing.period import BillingPeriod
from shunt.ingest.catalog import DirectorySource, MappingSource, load_feed
from shunt.services.billing import BillingOptions, BillingRun, bill_agreement, run_billing
from shunt.services.metering import MeterReader
from shunt.services.settlement import SettlementOptions, settle_feeder

__version__ = "0.6.0"

__all__ = [
    "BillingError",
    "BillingOptions",
    "BillingPeriod",
    "BillingRun",
    "CliError",
    "ConfigError",
    "DEFAULT_CONFIG",
    "DataError",
    "DirectorySource",
    "EngineConfig",
    "Feed",
    "IngestError",
    "MappingSource",
    "MeterError",
    "MeterReader",
    "Money",
    "Quantity",
    "Rate",
    "RatingError",
    "SettlementError",
    "SettlementOptions",
    "ShuntError",
    "TariffError",
    "Unit",
    "ValidationError",
    "__version__",
    "bill_agreement",
    "load_feed",
    "lookup_zone",
    "run_billing",
    "settle_feeder",
]
