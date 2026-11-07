"""Engine configuration.

Everything that a utility would set once and then leave alone lives in
:class:`EngineConfig`: the currency, how figures are rounded, the interval
resolution that data is normalised to, and the time zone the calendar is read
in.  The object is frozen; a caller that needs a variation asks for one with
:meth:`EngineConfig.replace`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from .errors import ConfigError
from .money import ROUNDING_MODES, RoundingMode
from .timeutil import DstRule, TimeZoneSpec

__all__ = ["EngineConfig", "ZONE_LIBRARY", "lookup_zone", "DEFAULT_CONFIG"]

#: Time zones the engine ships with.  A deployment adds its own by name.
ZONE_LIBRARY: dict[str, TimeZoneSpec] = {
    "UTC": TimeZoneSpec("UTC", 0),
    "NA_EASTERN": TimeZoneSpec(
        "NA_EASTERN",
        standard_offset_minutes=-300,
        dst_offset_minutes=60,
        dst_start=DstRule(month=3, weekday=6, occurrence=2, minute_of_day=120),
        dst_end=DstRule(month=11, weekday=6, occurrence=1, minute_of_day=120),
    ),
    "NA_CENTRAL": TimeZoneSpec(
        "NA_CENTRAL",
        standard_offset_minutes=-360,
        dst_offset_minutes=60,
        dst_start=DstRule(month=3, weekday=6, occurrence=2, minute_of_day=120),
        dst_end=DstRule(month=11, weekday=6, occurrence=1, minute_of_day=120),
    ),
    "NA_PACIFIC": TimeZoneSpec(
        "NA_PACIFIC",
        standard_offset_minutes=-480,
        dst_offset_minutes=60,
        dst_start=DstRule(month=3, weekday=6, occurrence=2, minute_of_day=120),
        dst_end=DstRule(month=11, weekday=6, occurrence=1, minute_of_day=120),
    ),
    "EU_CENTRAL": TimeZoneSpec(
        "EU_CENTRAL",
        standard_offset_minutes=60,
        dst_offset_minutes=60,
        dst_start=DstRule(month=3, weekday=6, occurrence=-1, minute_of_day=120),
        dst_end=DstRule(month=10, weekday=6, occurrence=-1, minute_of_day=180),
    ),
    "AU_EASTERN": TimeZoneSpec(
        "AU_EASTERN",
        standard_offset_minutes=600,
        dst_offset_minutes=60,
        dst_start=DstRule(month=10, weekday=6, occurrence=1, minute_of_day=120),
        dst_end=DstRule(month=4, weekday=6, occurrence=1, minute_of_day=180),
    ),
}


def lookup_zone(name: str) -> TimeZoneSpec:
    """Find a zone by name, case-insensitively."""

    wanted = name.strip().upper().replace("/", "_").replace("-", "_")
    if wanted not in ZONE_LIBRARY:
        raise ConfigError("unknown time zone", zone=name, known=sorted(ZONE_LIBRARY))
    return ZONE_LIBRARY[wanted]


@dataclass(frozen=True, slots=True)
class EngineConfig:
    """Settings shared by every stage of the pipeline."""

    currency: str = "USD"
    zone: TimeZoneSpec = ZONE_LIBRARY["UTC"]
    rounding: str = RoundingMode.HALF_EVEN
    resolution_minutes: int = 30
    energy_places: int = 3
    demand_places: int = 3
    #: Consumption above this multiple of the historic mean is flagged, not billed.
    spike_multiple: str = "4"
    #: Longest run of missing intervals the estimator will fill.
    max_estimate_gap: int = 96
    #: Settlement is considered reconciled inside this fraction of the total.
    settlement_tolerance: str = "0.005"
    invoice_prefix: str = "INV"

    def __post_init__(self) -> None:
        if self.rounding not in ROUNDING_MODES:
            raise ConfigError("unknown rounding mode", mode=self.rounding)
        if self.resolution_minutes <= 0 or 1440 % self.resolution_minutes:
            raise ConfigError(
                "resolution must divide a day evenly",
                resolution_minutes=self.resolution_minutes,
            )
        if not 0 <= self.energy_places <= 9:
            raise ConfigError("energy_places out of range", places=self.energy_places)
        if not 0 <= self.demand_places <= 9:
            raise ConfigError("demand_places out of range", places=self.demand_places)
        if self.max_estimate_gap < 0:
            raise ConfigError("max_estimate_gap must not be negative", value=self.max_estimate_gap)
        if len(self.currency) != 3:
            raise ConfigError("currency must be a three letter code", currency=self.currency)

    @property
    def intervals_per_day(self) -> int:
        return 1440 // self.resolution_minutes

    def replace(self, **changes: Any) -> EngineConfig:
        return replace(self, **changes)

    @classmethod
    def from_mapping(cls, values: Mapping[str, Any]) -> EngineConfig:
        """Build a config from a plain mapping, as read from a file."""

        known = {f for f in cls.__dataclass_fields__}
        unknown = sorted(set(values) - known - {"zone"})
        if unknown:
            raise ConfigError("unknown configuration keys", keys=unknown)
        prepared = dict(values)
        zone = prepared.get("zone")
        if isinstance(zone, str):
            prepared["zone"] = lookup_zone(zone)
        for key in ("resolution_minutes", "energy_places", "demand_places", "max_estimate_gap"):
            if key in prepared and prepared[key] is not None:
                prepared[key] = int(prepared[key])
        return cls(**prepared)

    def describe(self) -> str:
        return (
            f"currency={self.currency} zone={self.zone.name} "
            f"resolution={self.resolution_minutes}min rounding={self.rounding}"
        )


DEFAULT_CONFIG = EngineConfig()
