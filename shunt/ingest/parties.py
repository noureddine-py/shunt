"""Reading sites, meters and channels."""

from __future__ import annotations

from collections.abc import Sequence

from ..core.textio import Row, read_records
from ..errors import IngestError
from ..model.channel import Channel
from ..model.enums import (
    ChannelKind,
    CustomerClass,
    Direction,
    MeterStatus,
    ProfileClass,
    ServiceVoltage,
)
from ..model.meter import Meter
from ..model.site import Site
from ..units import Unit
from .coerce import (
    field_enum,
    field_int,
    field_text,
    optional_date,
    optional_decimal,
    optional_int,
)
from .spec import spec_for

__all__ = ["parse_sites", "parse_channels", "parse_meters"]


def parse_sites(text: str) -> tuple[Site, ...]:
    """Read ``sites.csv``."""

    spec = spec_for("sites")
    _, rows = read_records(text, required=spec.required)
    sites: list[Site] = []
    for row in rows:
        tags = row.optional("tags")
        sites.append(
            Site(
                site_id=field_text(row, "site_id"),
                name=field_text(row, "name", ""),
                customer_class=field_enum(row, "customer_class", CustomerClass.parse, CustomerClass.RESIDENTIAL),
                voltage=field_enum(row, "voltage", ServiceVoltage.parse, ServiceVoltage.SECONDARY),
                profile_class=field_enum(
                    row,
                    "profile_class",
                    ProfileClass.parse,
                    ProfileClass.DOMESTIC_UNRESTRICTED,
                ),
                feeder_id=field_text(row, "feeder_id", ""),
                connected_on=optional_date(row, "connected_on"),
                disconnected_on=optional_date(row, "disconnected_on"),
                floor_area_sqm=optional_decimal(row, "floor_area_sqm"),
                unmetered_load_w=optional_decimal(row, "unmetered_load_w"),
                tags=tuple(part.strip() for part in tags.split("|") if part.strip()) if tags else (),
            )
        )
    _reject_duplicates([site.site_id for site in sites], "site_id")
    return tuple(sites)


def parse_channels(text: str) -> tuple[Channel, ...]:
    """Read ``channels.csv``."""

    spec = spec_for("channels")
    _, rows = read_records(text, required=spec.required)
    channels = tuple(_channel_from_row(row) for row in rows)
    _reject_duplicates([str(channel.key) for channel in channels], "meter_id/channel_id")
    return channels


def _channel_from_row(row: Row) -> Channel:
    kind = field_enum(row, "kind", ChannelKind.parse, ChannelKind.ENERGY)
    unit_text = row.optional("unit")
    return Channel(
        channel_id=field_text(row, "channel_id"),
        meter_id=field_text(row, "meter_id"),
        kind=kind,
        direction=field_enum(row, "direction", Direction.parse, Direction.IMPORT),
        multiplier=optional_decimal(row, "multiplier") or 1,
        register_digits=field_int(row, "register_digits", 5),
        resolution_minutes=optional_int(row, "resolution_minutes") if row.has("resolution_minutes") else None,
        unit=Unit.parse(unit_text) if unit_text else kind.unit,
    )


def parse_meters(text: str, channels: Sequence[Channel] = ()) -> tuple[Meter, ...]:
    """Read ``meters.csv``, attaching the channels each meter owns."""

    spec = spec_for("meters")
    _, rows = read_records(text, required=spec.required)
    by_meter: dict[str, list[Channel]] = {}
    for channel in channels:
        by_meter.setdefault(channel.meter_id, []).append(channel)

    meters: list[Meter] = []
    for row in rows:
        meter_id = field_text(row, "meter_id")
        meters.append(
            Meter(
                meter_id=meter_id,
                site_id=field_text(row, "site_id"),
                serial=field_text(row, "serial", ""),
                status=field_enum(row, "status", MeterStatus.parse, MeterStatus.ACTIVE),
                installed_on=optional_date(row, "installed_on"),
                removed_on=optional_date(row, "removed_on"),
                channels=tuple(by_meter.get(_normalised(meter_id), ())),
            )
        )
    _reject_duplicates([meter.meter_id for meter in meters], "meter_id")
    known = {meter.meter_id for meter in meters}
    orphans = sorted({channel.meter_id for channel in channels if channel.meter_id not in known})
    if orphans:
        raise IngestError("channels name meters that do not exist", meters=orphans[:5], count=len(orphans))
    return tuple(meters)


def _normalised(value: str) -> str:
    from ..core.identity import normalise_id

    return normalise_id(value, "meter id")


def _reject_duplicates(values: Sequence[str], label: str) -> None:
    seen: set[str] = set()
    duplicates: list[str] = []
    for value in values:
        if value in seen:
            duplicates.append(value)
        seen.add(value)
    if duplicates:
        raise IngestError("duplicate rows", column=label, values=sorted(set(duplicates))[:5])
