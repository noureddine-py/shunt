"""Exception hierarchy for :mod:`shunt`.

Every error carries an optional bag of context values.  The engine is used
both as a library and behind a command line, and the context is what makes a
failure reportable without a traceback: the CLI prints ``message (key=value)``
and the ingest layer folds the same pairs into a diagnostic record.
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "ShuntError",
    "ConfigError",
    "DataError",
    "IngestError",
    "ValidationError",
    "SeriesError",
    "MeterError",
    "TariffError",
    "RatingError",
    "BillingError",
    "SettlementError",
    "CliError",
]


class ShuntError(Exception):
    """Base class for every error raised by the engine."""

    def __init__(self, message: str, **context: Any) -> None:
        super().__init__(message)
        self.message = message
        self.context: dict[str, Any] = {k: v for k, v in context.items() if v is not None}

    def __str__(self) -> str:
        if not self.context:
            return self.message
        rendered = ", ".join(f"{k}={self._render(v)}" for k, v in sorted(self.context.items()))
        return f"{self.message} ({rendered})"

    @staticmethod
    def _render(value: Any) -> str:
        if isinstance(value, str):
            return value
        return repr(value) if not isinstance(value, (int, float)) else str(value)

    def with_context(self, **context: Any) -> "ShuntError":
        """Return a copy of this error with extra context merged in."""

        merged = dict(self.context)
        merged.update({k: v for k, v in context.items() if v is not None})
        return type(self)(self.message, **merged)

    def as_dict(self) -> dict[str, Any]:
        return {"error": type(self).__name__, "message": self.message, "context": dict(self.context)}


class ConfigError(ShuntError):
    """The engine was configured with values it cannot honour."""


class DataError(ShuntError):
    """A record is internally inconsistent, independent of where it came from."""


class IngestError(DataError):
    """A source file could not be read, parsed or coerced."""


class ValidationError(DataError):
    """A cross-record rule was violated."""


class SeriesError(ShuntError):
    """Two interval series could not be combined, or an index was out of range."""


class MeterError(DataError):
    """A meter, channel or register read is not usable for billing."""


class TariffError(ShuntError):
    """A tariff definition is incomplete or contradictory."""


class RatingError(ShuntError):
    """A billing determinant could not be produced from the inputs given."""


class BillingError(ShuntError):
    """An invoice could not be assembled."""


class SettlementError(ShuntError):
    """Settlement inputs do not reconcile, or an allocation is impossible."""


class CliError(ShuntError):
    """The command line was invoked in a way the engine cannot act on."""
