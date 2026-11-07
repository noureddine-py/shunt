"""Reading sites, meters and channels."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from shunt.core.errors import IngestError
from shunt.core.units import Unit
from shunt.domain.channel import Channel
from shunt.domain.enums import (
    ChannelKind,
    CustomerClass,
    Direction,
    MeterStatus,
    ProfileClass,
    ServiceVoltage,
)
from shunt.domain.meter import Meter
from shunt.domain.site import Site

from .coerce import (
    field_decimal,
    field_enum,
    field_int,
    field_text,
    located,
    optional_date,
    optional_decimal,
    optional_int,
    reject_duplicates,
)
from .spec import spec_for
from .textio import Row, read_records

__all__ = ["parse_sites", "parse_channels", "parse_meters"]


def parse_sites(text: str) -> tuple[Site, ...]:
    """Read ``sites.csv``."""

    spec = spec_for("sites")
    _, rows = read_records(text, required=spec.required)
    sites: list[Site] = []
    for row in rows:
        tags = row.optional("tags")
        with located(row):
            sites.append(
                Site(
                    site_id=field_text(row, "site_id"),
                    name=field_text(row, "name", ""),
                    customer_class=field_enum(
                        row, "customer_class", CustomerClass.parse, CustomerClass.RESIDENTIAL
                    ),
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
    reject_duplicates([(site.site_id, row.line) for site, row in zip(sites, rows)], "site_id")
    return tuple(sites)


def parse_channels(text: str) -> tuple[Channel, ...]:
    """Read ``channels.csv``."""

    spec = spec_for("channels")
    _, rows = read_records(text, required=spec.required)
    channels = tuple(_channel_from_row(row) for row in rows)
    reject_duplicates(
        [(str(channel.key), row.line) for channel, row in zip(channels, rows)],
        "meter_id/channel_id",
    )
    return channels


def _channel_from_row(row: Row) -> Channel:
    with located(row):
        kind = field_enum(row, "kind", ChannelKind.parse, ChannelKind.ENERGY)
        unit_text = row.optional("unit")
        return Channel(
            channel_id=field_text(row, "channel_id"),
            meter_id=field_text(row, "meter_id"),
            kind=kind,
            direction=field_enum(row, "direction", Direction.parse, Direction.IMPORT),
            multiplier=field_decimal(row, "multiplier", Decimal(1)),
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
        with located(row):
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
    reject_duplicates([(meter.meter_id, row.line) for meter, row in zip(meters, rows)], "meter_id")
    known = {meter.meter_id for meter in meters}
    orphans = sorted({channel.meter_id for channel in channels if channel.meter_id not in known})
    if orphans:
        raise IngestError("channels name meters that do not exist", meters=orphans[:5], count=len(orphans))
    return tuple(meters)


def _normalised(value: str) -> str:
    from shunt.core.identity import normalise_id

    return normalise_id(value, "meter id")
