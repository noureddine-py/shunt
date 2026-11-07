"""The shape of every file the engine reads.

Keeping the column lists in one place means the CLI can describe a feed, the
validator can name a missing column before parsing starts, and a change to a
file format is one edit rather than a hunt through the readers.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from shunt.core.errors import IngestError

__all__ = ["FileSpec", "FEED_SPECS", "spec_for", "known_files", "describe_feed"]


@dataclass(frozen=True, slots=True)
class FileSpec:
    """One file of a feed: its name, its columns and what it holds."""

    name: str
    required: tuple[str, ...]
    optional: tuple[str, ...] = field(default_factory=tuple)
    description: str = ""
    mandatory: bool = False

    @property
    def filename(self) -> str:
        return f"{self.name}.csv"

    @property
    def columns(self) -> tuple[str, ...]:
        return self.required + self.optional

    def unknown_columns(self, header: Iterable[str]) -> tuple[str, ...]:
        known = set(self.columns)
        return tuple(name for name in header if name not in known)

    def missing_columns(self, header: Iterable[str]) -> tuple[str, ...]:
        present = set(header)
        return tuple(name for name in self.required if name not in present)

    def describe(self) -> str:
        flag = "required" if self.mandatory else "optional"
        return f"{self.filename} ({flag}): {', '.join(self.required)}"


FEED_SPECS: tuple[FileSpec, ...] = (
    FileSpec(
        name="sites",
        required=("site_id",),
        optional=(
            "name",
            "customer_class",
            "voltage",
            "profile_class",
            "feeder_id",
            "connected_on",
            "disconnected_on",
            "floor_area_sqm",
            "unmetered_load_w",
            "tags",
        ),
        description="service points",
        mandatory=True,
    ),
    FileSpec(
        name="meters",
        required=("meter_id", "site_id"),
        optional=("serial", "status", "installed_on", "removed_on"),
        description="metering equipment",
        mandatory=True,
    ),
    FileSpec(
        name="channels",
        required=("meter_id", "channel_id"),
        optional=("kind", "direction", "multiplier", "register_digits", "resolution_minutes", "unit"),
        description="measured streams",
        mandatory=True,
    ),
    FileSpec(
        name="accounts",
        required=("account_id",),
        optional=("name", "customer_class", "currency", "cycle_code", "tax_zone", "opened_on", "closed_on"),
        description="billing relationships",
        mandatory=True,
    ),
    FileSpec(
        name="cycles",
        required=("cycle_code",),
        optional=("kind", "anchor_day", "length_days"),
        description="billing cycles",
    ),
    FileSpec(
        name="agreements",
        required=("agreement_id", "account_id", "site_id", "tariff_code", "start_on"),
        optional=("end_on", "contracted_demand_kw", "ratchet_percent", "power_factor_target", "meter_ids"),
        description="supply agreements",
        mandatory=True,
    ),
    FileSpec(
        name="tariffs",
        required=("tariff_code", "effective_from", "component_code", "component_kind"),
        optional=(
            "name",
            "customer_class",
            "effective_to",
            "calendar_code",
            "currency",
            "rate",
            "basis",
            "tou_period",
            "direction",
            "blocks",
            "ratchet_percent",
            "minimum_kw",
            "power_factor_threshold",
            "amount",
            "description",
        ),
        description="published rate structures",
        mandatory=True,
    ),
    FileSpec(
        name="calendars",
        required=("calendar_code", "season", "day_type", "period", "period_kind", "start_time", "end_time"),
        optional=("name", "season_start", "season_end"),
        description="time-of-use calendars",
    ),
    FileSpec(
        name="holidays",
        required=("calendar_code", "holiday_on"),
        optional=("name",),
        description="public holidays by calendar",
    ),
    FileSpec(
        name="reads",
        required=("meter_id", "channel_id", "read_on", "register"),
        optional=("read_type", "quality", "read_at", "source"),
        description="cumulative register reads",
    ),
    FileSpec(
        name="intervals",
        required=("meter_id", "channel_id", "start", "value"),
        optional=("duration_minutes", "quality", "source"),
        description="interval meter data",
    ),
    FileSpec(
        name="network",
        required=("feeder_id", "substation_id"),
        optional=("name", "nominal_voltage", "loss_percent", "substation_name", "substation_voltage"),
        description="feeders and substations",
    ),
    FileSpec(
        name="losses",
        required=("voltage", "loss_percent"),
        description="loss percentages by service voltage",
    ),
)

_BY_NAME: Mapping[str, FileSpec] = {spec.name: spec for spec in FEED_SPECS}


def spec_for(name: str) -> FileSpec:
    key = name.strip().lower().removesuffix(".csv")
    if key not in _BY_NAME:
        raise IngestError("unknown feed file", name=name, known=sorted(_BY_NAME))
    return _BY_NAME[key]


def known_files() -> tuple[str, ...]:
    return tuple(spec.filename for spec in FEED_SPECS)


def describe_feed() -> str:
    return "\n".join(spec.describe() for spec in FEED_SPECS)
