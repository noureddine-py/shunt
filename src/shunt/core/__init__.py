"""The foundation every other package builds on.

Nothing here knows about meters, tariffs or files.  It is the vocabulary the
rest of the engine is written in: errors that carry context, quantities and
money as ``Decimal``, time zones and half-open ranges, identifiers,
diagnostics, registries, stable fingerprints and the engine configuration.
"""

from .config import DEFAULT_CONFIG, EngineConfig, lookup_zone
from .diagnostics import Diagnostic, DiagnosticLog, Severity
from .errors import (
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
from .hashing import canonical, fingerprint, short_fingerprint
from .identity import ChannelKey, Identifier, normalise_id
from .money import Money, Rate
from .registry import Registry
from .units import Quantity, Unit, to_decimal

__all__ = [
    "BillingError",
    "ChannelKey",
    "CliError",
    "ConfigError",
    "DEFAULT_CONFIG",
    "DataError",
    "Diagnostic",
    "DiagnosticLog",
    "EngineConfig",
    "Identifier",
    "IngestError",
    "MeterError",
    "Money",
    "Quantity",
    "Rate",
    "RatingError",
    "Registry",
    "SettlementError",
    "Severity",
    "ShuntError",
    "TariffError",
    "Unit",
    "ValidationError",
    "canonical",
    "fingerprint",
    "lookup_zone",
    "normalise_id",
    "short_fingerprint",
    "to_decimal",
]
