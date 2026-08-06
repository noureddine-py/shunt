"""Charge lines: what appears on an invoice.

A :class:`ChargeLine` is a :class:`~shunt.tariff.components.RatedCharge` that
has been placed on a document — it has a sequence number, it belongs to a
period, and its amount has been rounded to the currency's minor unit.  Rating
works at full precision; rounding happens exactly once, here.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from ..errors import BillingError
from ..model.enums import ChargeKind
from ..model.quality import Quality
from ..money import Money, Rate, RoundingMode, sum_money
from ..tariff.components import RatedCharge
from ..units import Quantity

__all__ = [
    "ChargeLine",
    "lines_from_charges",
    "total_of",
    "group_by_kind",
    "subtotal_by_period",
    "taxable_base",
    "energy_quantity",
]


@dataclass(frozen=True, slots=True)
class ChargeLine:
    """One printed line of an invoice."""

    sequence: int
    code: str
    kind: ChargeKind
    description: str
    amount: Money
    quantity: Quantity | None = None
    rate: Rate | None = None
    period: str | None = None
    quality: Quality = Quality.ACTUAL
    detail: tuple[str, ...] = field(default_factory=tuple)

    @property
    def is_credit(self) -> bool:
        return self.kind is ChargeKind.CREDIT

    @property
    def signed_amount(self) -> Money:
        return -self.amount if self.is_credit else self.amount

    @property
    def is_taxable(self) -> bool:
        return self.kind.is_taxable

    @property
    def is_estimated(self) -> bool:
        """True for anything that was not measured, including suspect data."""

        return not self.quality.is_measured

    def with_sequence(self, sequence: int) -> ChargeLine:
        return ChargeLine(
            sequence=sequence,
            code=self.code,
            kind=self.kind,
            description=self.description,
            amount=self.amount,
            quantity=self.quantity,
            rate=self.rate,
            period=self.period,
            quality=self.quality,
            detail=self.detail,
        )

    def describe(self) -> str:
        quantity = self.quantity.format() if self.quantity is not None else ""
        rate = self.rate.format() if self.rate is not None else ""
        middle = f"{quantity} @ {rate}".strip(" @")
        return f"{self.sequence:>3} {self.code:<14} {middle:<34} {self.amount.format():>14}"


def lines_from_charges(
    charges: Sequence[RatedCharge],
    rounding: str = RoundingMode.HALF_EVEN,
    start_at: int = 1,
) -> tuple[ChargeLine, ...]:
    """Round rated charges and number them."""

    lines: list[ChargeLine] = []
    for offset, charge in enumerate(charges):
        lines.append(
            ChargeLine(
                sequence=start_at + offset,
                code=charge.code,
                kind=charge.kind,
                description=charge.description or charge.code,
                amount=charge.amount.rounded(rounding),
                quantity=charge.quantity,
                rate=charge.rate,
                period=charge.period,
                quality=charge.quality,
                detail=charge.detail,
            )
        )
    return tuple(lines)


def total_of(lines: Iterable[ChargeLine], currency: str = "USD") -> Money:
    """Add lines up, subtracting credits."""

    total = Money.zero(currency)
    for line in lines:
        if line.amount.currency != currency:
            raise BillingError(
                "invoice lines are in more than one currency",
                expected=currency,
                found=line.amount.currency,
            )
        total = total + line.signed_amount
    return total


def group_by_kind(lines: Iterable[ChargeLine]) -> dict[ChargeKind, tuple[ChargeLine, ...]]:
    grouped: dict[ChargeKind, list[ChargeLine]] = {}
    for line in lines:
        grouped.setdefault(line.kind, []).append(line)
    return {kind: tuple(items) for kind, items in grouped.items()}


def subtotal_by_period(lines: Iterable[ChargeLine], currency: str = "USD") -> dict[str, Money]:
    """Subtotals by time-of-use period, with ``""`` for lines that have none."""

    totals: dict[str, Money] = {}
    for line in lines:
        key = line.period or ""
        totals[key] = totals.get(key, Money.zero(currency)) + line.signed_amount
    return totals


def taxable_base(lines: Iterable[ChargeLine], currency: str = "USD") -> Money:
    """The part of a bill tax is computed on."""

    return sum_money((line.signed_amount for line in lines if line.is_taxable), currency)


def energy_quantity(lines: Iterable[ChargeLine]) -> Decimal:
    """Total billed energy across every energy line, for the invoice summary."""

    total = Decimal(0)
    for line in lines:
        if line.kind is ChargeKind.ENERGY and line.quantity is not None:
            total += line.quantity.value
    return total
