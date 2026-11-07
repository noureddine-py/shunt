"""Meters — the equipment installed at a site."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from shunt.core.errors import MeterError
from shunt.core.identity import normalise_id

from .channel import Channel
from .enums import ChannelKind, Direction, MeterStatus

__all__ = ["Meter"]


@dataclass(frozen=True, slots=True)
class Meter:
    """A meter and the channels it records.

    Meters move: one is removed and another installed on the same site, often
    mid-billing-period.  ``installed_on`` and ``removed_on`` bound the days for
    which this meter's readings are the site's readings.
    """

    meter_id: str
    site_id: str
    serial: str = ""
    status: MeterStatus = MeterStatus.ACTIVE
    installed_on: date | None = None
    removed_on: date | None = None
    channels: tuple[Channel, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        object.__setattr__(self, "meter_id", normalise_id(self.meter_id, "meter id"))
        object.__setattr__(self, "site_id", normalise_id(self.site_id, "site id"))
        seen: set[str] = set()
        for channel in self.channels:
            if channel.meter_id != self.meter_id:
                raise MeterError(
                    "channel belongs to a different meter",
                    meter_id=self.meter_id,
                    channel_id=channel.channel_id,
                    owner=channel.meter_id,
                )
            if channel.channel_id in seen:
                raise MeterError("duplicate channel", meter_id=self.meter_id, channel_id=channel.channel_id)
            seen.add(channel.channel_id)
        if (
            self.installed_on is not None
            and self.removed_on is not None
            and self.removed_on < self.installed_on
        ):
            raise MeterError(
                "meter was removed before it was installed",
                meter_id=self.meter_id,
                installed_on=self.installed_on.isoformat(),
                removed_on=self.removed_on.isoformat(),
            )

    @property
    def is_interval(self) -> bool:
        """True when any channel records interval data."""

        return any(channel.is_interval for channel in self.channels)

    @property
    def bills(self) -> bool:
        return self.status.bills

    @property
    def channel_ids(self) -> tuple[str, ...]:
        return tuple(channel.channel_id for channel in self.channels)

    def channel(self, channel_id: str) -> Channel:
        wanted = normalise_id(channel_id, "channel id")
        for channel in self.channels:
            if channel.channel_id == wanted:
                return channel
        raise MeterError("unknown channel", meter_id=self.meter_id, channel_id=channel_id)

    def has_channel(self, channel_id: str) -> bool:
        try:
            self.channel(channel_id)
        except MeterError:
            return False
        return True

    def channels_of(
        self,
        kind: ChannelKind | None = None,
        direction: Direction | None = None,
    ) -> tuple[Channel, ...]:
        return tuple(
            channel
            for channel in self.channels
            if (kind is None or channel.kind is kind)
            and (direction is None or channel.direction is direction)
        )

    def is_installed_on(self, day: date) -> bool:
        if self.installed_on is not None and day < self.installed_on:
            return False
        if self.removed_on is not None and day >= self.removed_on:
            return False
        return True

    def overlaps(self, other: Meter) -> bool:
        """Whether two meters claim the same site on the same day."""

        if self.site_id != other.site_id or self.meter_id == other.meter_id:
            return False
        start = _latest(self.installed_on, other.installed_on)
        end = _earliest(self.removed_on, other.removed_on)
        if start is None or end is None:
            return True
        return start < end

    def with_channels(self, channels: tuple[Channel, ...]) -> Meter:
        return Meter(
            meter_id=self.meter_id,
            site_id=self.site_id,
            serial=self.serial,
            status=self.status,
            installed_on=self.installed_on,
            removed_on=self.removed_on,
            channels=channels,
        )

    def describe(self) -> str:
        channels = ", ".join(channel.channel_id for channel in self.channels) or "no channels"
        return f"{self.meter_id} at {self.site_id} [{self.status.label}] ({channels})"


def _latest(left: date | None, right: date | None) -> date | None:
    if left is None:
        return right
    if right is None:
        return left
    return max(left, right)


def _earliest(left: date | None, right: date | None) -> date | None:
    if left is None:
        return right
    if right is None:
        return left
    return min(left, right)
