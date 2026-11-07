"""Channels — one stream of readings from one meter."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from shunt.core.errors import DataError
from shunt.core.identity import ChannelKey, normalise_id
from shunt.core.units import Quantity, Unit, to_decimal

from .enums import ChannelKind, Direction

__all__ = ["Channel"]


@dataclass(frozen=True, slots=True)
class Channel:
    """A measured stream: what it measures, which way, and at what scale.

    ``multiplier`` converts a raw register or interval pulse count into the
    engineering unit.  ``register_digits`` is the number of dials on the
    register and decides where a cumulative read rolls over.  ``unit`` may be
    left out, in which case it is the unit of ``kind``; read
    :attr:`engineering_unit` rather than ``unit`` when a unit is required.
    """

    channel_id: str
    meter_id: str
    kind: ChannelKind = ChannelKind.ENERGY
    direction: Direction = Direction.IMPORT
    multiplier: Decimal = Decimal("1")
    register_digits: int = 5
    resolution_minutes: int | None = 30
    unit: Unit | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "channel_id", normalise_id(self.channel_id, "channel id"))
        object.__setattr__(self, "meter_id", normalise_id(self.meter_id, "meter id"))
        multiplier = to_decimal(self.multiplier)
        if multiplier <= 0:
            raise DataError("multiplier must be positive", channel=str(self.key), value=str(multiplier))
        object.__setattr__(self, "multiplier", multiplier)
        if not 1 <= self.register_digits <= 12:
            raise DataError(
                "register digits out of range",
                channel=str(self.key),
                digits=self.register_digits,
            )
        if self.resolution_minutes is not None and (
            self.resolution_minutes <= 0 or 1440 % self.resolution_minutes
        ):
            raise DataError(
                "channel resolution must divide a day evenly",
                channel=str(self.key),
                resolution_minutes=self.resolution_minutes,
            )
        unit = self.unit if self.unit is not None else self.kind.unit
        if unit.dimension is not self.kind.unit.dimension:
            raise DataError(
                "channel unit does not match what the channel measures",
                channel=str(self.key),
                unit=unit.symbol,
                kind=self.kind.label,
            )
        object.__setattr__(self, "unit", unit)

    @property
    def engineering_unit(self) -> Unit:
        """The unit readings are recorded in, never ``None``.

        ``unit`` is optional so a channel can be declared by kind alone, and
        construction fills it in, but its declared type still admits
        ``None``.  This is the same value with the type the rest of the
        engine needs.
        """

        return self.unit if self.unit is not None else self.kind.unit

    @property
    def key(self) -> ChannelKey:
        return ChannelKey(self.meter_id, self.channel_id)

    @property
    def is_interval(self) -> bool:
        """Interval channels carry a resolution; register-only channels do not."""

        return self.resolution_minutes is not None

    @property
    def rollover(self) -> Decimal:
        """The register value at which the dials return to zero."""

        return Decimal(10) ** self.register_digits

    @property
    def is_export(self) -> bool:
        return self.direction is Direction.EXPORT

    def scale(self, raw: object) -> Quantity:
        """Apply the multiplier to a raw reading."""

        return Quantity(to_decimal(raw) * self.multiplier, self.engineering_unit)

    def intervals_per_day(self) -> int:
        if self.resolution_minutes is None:
            raise DataError("channel is not an interval channel", channel=str(self.key))
        return 1440 // self.resolution_minutes

    def describe(self) -> str:
        span = f"{self.resolution_minutes}min" if self.is_interval else "register"
        return f"{self.key} {self.kind.label}/{self.direction.label} {span} x{self.multiplier}"
