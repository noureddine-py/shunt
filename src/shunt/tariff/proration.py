"""Proration.

Bills are rarely for a whole nominal period: a customer moves in on the 12th,
a tariff changes on the 1st, a meter is exchanged mid-cycle.  Every one of
those cases splits a charge that was published per month into a charge for
part of a month, and the basis on which that split is made is a tariff policy
rather than an arithmetic detail.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from shunt.core.errors import TariffError
from shunt.core.money import Money, Rate
from shunt.core.timeutil import days_between, month_end, month_start
from shunt.core.units import to_decimal

__all__ = [
    "ProrationBasis",
    "month_length",
    "ProrationFactor",
    "factor_for",
    "prorate_amount",
    "prorate_threshold",
    "daily_amount",
    "split_days",
]


class ProrationBasis(Enum):
    """What the denominator is when a period charge is split."""

    NONE = ("none", ("full", "whole"))
    NOMINAL_DAYS = ("nominal_days", ("thirty", "30"))
    CALENDAR_DAYS = ("calendar_days", ("actual", "month_length"))
    #: Against the length of the billing period itself.
    BILLING_PERIOD = ("billing_period", ("period", "period_days"))

    def __init__(self, label: str, aliases: tuple[str, ...]) -> None:
        self.label = label
        self.aliases = aliases

    @classmethod
    def parse(cls, text: str) -> ProrationBasis:
        wanted = str(text).strip().lower().replace("-", "_")
        for member in cls:
            if member.label == wanted or wanted in member.aliases:
                return member
        raise TariffError("unknown proration basis", value=text)


@dataclass(frozen=True, slots=True)
class ProrationFactor:
    """The fraction of a nominal period a charge is being billed for."""

    billed_days: int
    nominal_days: int
    basis: ProrationBasis

    def __post_init__(self) -> None:
        if self.billed_days < 0:
            raise TariffError("billed days must not be negative", days=self.billed_days)
        if self.nominal_days <= 0:
            raise TariffError("nominal days must be positive", days=self.nominal_days)

    @property
    def value(self) -> Decimal:
        if self.basis is ProrationBasis.NONE:
            return Decimal(1)
        return Decimal(self.billed_days) / Decimal(self.nominal_days)

    @property
    def is_partial(self) -> bool:
        return self.value != Decimal(1)

    def describe(self) -> str:
        return f"{self.billed_days}/{self.nominal_days} days ({self.basis.label})"


def factor_for(
    start: date,
    end: date,
    basis: ProrationBasis = ProrationBasis.NOMINAL_DAYS,
    nominal_days: int = 30,
) -> ProrationFactor:
    """The proration factor for the half-open range ``[start, end)``."""

    billed = days_between(start, end)
    if billed < 0:
        raise TariffError("range runs backwards", start=start.isoformat(), end=end.isoformat())
    if basis is ProrationBasis.CALENDAR_DAYS:
        denominator = month_length(start)
    else:
        denominator = nominal_days
    return ProrationFactor(billed, denominator, basis)


def month_length(day: date) -> int:
    """Days in the calendar month containing ``day``."""

    return days_between(month_start(day), month_end(day)) + 1


def prorate_amount(amount: Money, factor: ProrationFactor) -> Money:
    """Scale a period charge by a proration factor."""

    return amount * factor.value


def daily_amount(rate: Rate, days: int) -> Money:
    """A per-day rate over a whole number of days."""

    if days < 0:
        raise TariffError("cannot bill a negative number of days", days=days)
    return rate.apply(Decimal(days))


def prorate_threshold(threshold: object, factor: ProrationFactor) -> Decimal:
    """Scale a block threshold to the part of the period being billed."""

    value = to_decimal(threshold)
    if value < 0:
        raise TariffError("threshold must not be negative", value=str(value))
    return value * factor.value


def split_days(start: date, end: date, boundary: date) -> tuple[int, int]:
    """Days before and from ``boundary`` inside ``[start, end)``."""

    if end < start:
        raise TariffError("range runs backwards", start=start.isoformat(), end=end.isoformat())
    if boundary <= start:
        return 0, days_between(start, end)
    if boundary >= end:
        return days_between(start, end), 0
    return days_between(start, boundary), days_between(boundary, end)
