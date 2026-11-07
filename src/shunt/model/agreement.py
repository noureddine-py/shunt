"""Supply agreements: which tariff applies to which site, and when."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from shunt.core.errors import DataError
from shunt.core.identity import normalise_id
from shunt.core.units import to_decimal

__all__ = ["Agreement"]


@dataclass(frozen=True, slots=True)
class Agreement:
    """One account taking supply at one site on one tariff for a span of days.

    The span is half-open: ``start_on`` is the first billed day and ``end_on``,
    when present, is the first day *not* billed.  Agreements on the same site
    must not overlap, which is what :meth:`overlaps` is for.
    """

    agreement_id: str
    account_id: str
    site_id: str
    tariff_code: str
    start_on: date
    end_on: date | None = None
    contracted_demand_kw: Decimal | None = None
    ratchet_percent: Decimal | None = None
    power_factor_target: Decimal | None = None
    meter_ids: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        object.__setattr__(self, "agreement_id", normalise_id(self.agreement_id, "agreement id"))
        object.__setattr__(self, "account_id", normalise_id(self.account_id, "account id"))
        object.__setattr__(self, "site_id", normalise_id(self.site_id, "site id"))
        object.__setattr__(self, "tariff_code", normalise_id(self.tariff_code, "tariff code"))
        object.__setattr__(
            self,
            "meter_ids",
            tuple(normalise_id(m, "meter id") for m in self.meter_ids),
        )
        if self.end_on is not None and self.end_on <= self.start_on:
            raise DataError(
                "agreement ends on or before it starts",
                agreement_id=self.agreement_id,
                start_on=self.start_on.isoformat(),
                end_on=self.end_on.isoformat(),
            )
        for name in ("contracted_demand_kw", "ratchet_percent", "power_factor_target"):
            value = getattr(self, name)
            if value is None:
                continue
            number = to_decimal(value)
            if number < 0:
                raise DataError(f"{name} must not be negative", agreement_id=self.agreement_id)
            object.__setattr__(self, name, number)
        if self.ratchet_percent is not None and self.ratchet_percent > 100:
            raise DataError(
                "ratchet percent is a percentage of the historic peak",
                agreement_id=self.agreement_id,
                value=str(self.ratchet_percent),
            )
        if self.power_factor_target is not None and not 0 < self.power_factor_target <= 1:
            raise DataError(
                "power factor target must be in (0, 1]",
                agreement_id=self.agreement_id,
                value=str(self.power_factor_target),
            )

    @property
    def is_open_ended(self) -> bool:
        return self.end_on is None

    @property
    def has_ratchet(self) -> bool:
        return self.ratchet_percent is not None and self.ratchet_percent > 0

    def covers(self, day: date) -> bool:
        if day < self.start_on:
            return False
        return self.end_on is None or day < self.end_on

    def covered_days(self, start: date, end: date) -> int:
        """Days of ``[start, end)`` that this agreement is responsible for."""

        if end < start:
            raise DataError("range runs backwards", agreement_id=self.agreement_id)
        lower = max(start, self.start_on)
        upper = min(end, self.end_on) if self.end_on else end
        return max(0, (upper - lower).days)

    def clipped_to(self, start: date, end: date) -> tuple[date, date] | None:
        """The part of ``[start, end)`` this agreement covers, or ``None``."""

        lower = max(start, self.start_on)
        upper = min(end, self.end_on) if self.end_on else end
        return (lower, upper) if lower < upper else None

    def overlaps(self, other: Agreement) -> bool:
        if self.site_id != other.site_id or self.agreement_id == other.agreement_id:
            return False
        start = max(self.start_on, other.start_on)
        ends = [d for d in (self.end_on, other.end_on) if d is not None]
        end = min(ends) if ends else None
        return end is None or start < end

    def describe(self) -> str:
        end = self.end_on.isoformat() if self.end_on else "open"
        return f"{self.agreement_id} {self.site_id} on {self.tariff_code} {self.start_on.isoformat()}..{end}"
