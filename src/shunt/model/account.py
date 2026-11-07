"""Accounts and the cycle they are billed on."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from shunt.core.errors import DataError
from shunt.core.identity import normalise_id

from .enums import CustomerClass, CycleKind

__all__ = ["BillingCycle", "Account"]


@dataclass(frozen=True, slots=True)
class BillingCycle:
    """How an account's billing periods are laid out.

    A monthly cycle reads on ``anchor_day`` of each month, clamped to the end
    of short months.  A fixed-day cycle counts ``length_days`` from the last
    period end, which is how large industrial accounts on 28-day cycles work.
    """

    code: str
    kind: CycleKind = CycleKind.MONTHLY
    anchor_day: int = 1
    length_days: int = 30

    def __post_init__(self) -> None:
        object.__setattr__(self, "code", normalise_id(self.code, "cycle code"))
        if self.kind is CycleKind.FIXED_DAYS:
            if self.length_days < 1:
                raise DataError("cycle length must be at least one day", cycle=self.code)
        elif not 1 <= self.anchor_day <= 28:
            raise DataError(
                "monthly cycles anchor on days 1 to 28 so every month has one",
                cycle=self.code,
                anchor_day=self.anchor_day,
            )

    @property
    def months_per_period(self) -> int:
        if self.kind is CycleKind.MONTHLY:
            return 1
        if self.kind is CycleKind.QUARTERLY:
            return 3
        return 0

    @property
    def is_calendar_aligned(self) -> bool:
        return self.kind in (CycleKind.MONTHLY, CycleKind.QUARTERLY)

    def nominal_days(self) -> int:
        """The length the cycle is nominally billed over, used for proration."""

        if self.kind is CycleKind.FIXED_DAYS:
            return self.length_days
        return 30 * self.months_per_period


@dataclass(frozen=True, slots=True)
class Account:
    """A billing relationship with a customer."""

    account_id: str
    name: str = ""
    customer_class: CustomerClass = CustomerClass.RESIDENTIAL
    currency: str = "USD"
    cycle: BillingCycle = BillingCycle("MONTHLY-1")
    tax_zone: str = "DEFAULT"
    opened_on: date | None = None
    closed_on: date | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "account_id", normalise_id(self.account_id, "account id"))
        object.__setattr__(self, "currency", self.currency.strip().upper())
        object.__setattr__(self, "tax_zone", normalise_id(self.tax_zone, "tax zone"))
        if len(self.currency) != 3:
            raise DataError("currency must be a three letter code", account_id=self.account_id)
        if self.opened_on and self.closed_on and self.closed_on < self.opened_on:
            raise DataError("account closed before it opened", account_id=self.account_id)

    @property
    def is_open(self) -> bool:
        return self.closed_on is None

    def is_open_on(self, day: date) -> bool:
        if self.opened_on is not None and day < self.opened_on:
            return False
        if self.closed_on is not None and day >= self.closed_on:
            return False
        return True

    def describe(self) -> str:
        return f"{self.account_id} {self.name} [{self.customer_class.label}] {self.currency}"
