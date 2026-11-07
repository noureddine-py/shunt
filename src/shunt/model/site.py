"""Sites — the physical points at which energy is delivered."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from shunt.core.errors import DataError
from shunt.core.identity import normalise_id
from shunt.core.units import to_decimal

from .enums import CustomerClass, ProfileClass, ServiceVoltage

__all__ = ["Site"]


@dataclass(frozen=True, slots=True)
class Site:
    """A service point: one address, one connection, one settlement identity.

    A site outlives the meters installed at it, so everything that is a
    property of the *connection* rather than of the equipment belongs here.
    """

    site_id: str
    name: str = ""
    customer_class: CustomerClass = CustomerClass.RESIDENTIAL
    voltage: ServiceVoltage = ServiceVoltage.SECONDARY
    profile_class: ProfileClass = ProfileClass.DOMESTIC_UNRESTRICTED
    feeder_id: str = ""
    connected_on: date | None = None
    disconnected_on: date | None = None
    floor_area_sqm: Decimal | None = None
    #: Declared load for connections that are billed without a meter.
    unmetered_load_w: Decimal | None = None
    tags: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        object.__setattr__(self, "site_id", normalise_id(self.site_id, "site id"))
        if self.feeder_id:
            object.__setattr__(self, "feeder_id", normalise_id(self.feeder_id, "feeder id"))
        if self.floor_area_sqm is not None:
            area = to_decimal(self.floor_area_sqm)
            if area <= 0:
                raise DataError("floor area must be positive", site_id=self.site_id)
            object.__setattr__(self, "floor_area_sqm", area)
        if self.unmetered_load_w is not None:
            load = to_decimal(self.unmetered_load_w)
            if load < 0:
                raise DataError("unmetered load must not be negative", site_id=self.site_id)
            object.__setattr__(self, "unmetered_load_w", load)
        if (
            self.connected_on is not None
            and self.disconnected_on is not None
            and self.disconnected_on < self.connected_on
        ):
            raise DataError(
                "site was disconnected before it was connected",
                site_id=self.site_id,
                connected_on=self.connected_on.isoformat(),
                disconnected_on=self.disconnected_on.isoformat(),
            )

    @property
    def is_unmetered(self) -> bool:
        """Streetlighting and similar loads that settle from a declared load."""

        return self.profile_class is ProfileClass.UNMETERED

    @property
    def is_demand_billed(self) -> bool:
        return self.customer_class.is_demand_billed

    def is_connected_on(self, day: date) -> bool:
        """Whether the site was taking supply on ``day``."""

        if self.connected_on is not None and day < self.connected_on:
            return False
        if self.disconnected_on is not None and day >= self.disconnected_on:
            return False
        return True

    def connected_days(self, start: date, end: date) -> int:
        """How many days of ``[start, end)`` the site was connected for."""

        if end < start:
            raise DataError("range runs backwards", site_id=self.site_id)
        lower = max(start, self.connected_on) if self.connected_on else start
        upper = min(end, self.disconnected_on) if self.disconnected_on else end
        return max(0, (upper - lower).days)

    def has_tag(self, tag: str) -> bool:
        return tag.strip().lower() in {t.strip().lower() for t in self.tags}

    def describe(self) -> str:
        label = self.name or self.site_id
        return f"{label} ({self.customer_class.label}, {self.voltage.label})"
