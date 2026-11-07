"""shunt — a dependency-free metering, tariff and settlement engine.

The package is layered, and each layer only knows about the ones below it:

``core``
    identifiers, diagnostics, registries and delimited-text IO;
``model``
    the reference data — sites, meters, tariffs, calendars, readings;
``series``
    the dense interval series everything downstream is measured on;
``ingest``
    turning files into validated model objects;
``vee``
    validate, estimate and edit the meter data;
``derive`` / ``tariff``
    billing determinants, and the rate structures priced against them;
``billing`` / ``settlement``
    invoices, and the reconciliation of a network against its customers;
``analysis`` / ``report`` / ``cli``
    what people look at.

The quickest way in is :func:`shunt.ingest.load_feed` followed by
:func:`shunt.services.run_billing`.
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

__version__ = "0.6.0"

__all__ = [
    "BillingError",
    "CliError",
    "ConfigError",
    "DEFAULT_CONFIG",
    "DataError",
    "EngineConfig",
    "IngestError",
    "MeterError",
    "Money",
    "Quantity",
    "Rate",
    "RatingError",
    "SettlementError",
    "ShuntError",
    "TariffError",
    "Unit",
    "ValidationError",
    "__version__",
    "lookup_zone",
]
