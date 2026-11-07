"""Adjustments: amounts added to a bill that no tariff produced.

A rebill, a goodwill credit, a late-payment fee — each is an amount with a
reason, a date and a reference to what it relates to.  Adjustments carry their
own taxability because a goodwill credit against an already-taxed bill must
not generate a second round of tax.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date

from shunt.core.errors import BillingError
from shunt.core.identity import normalise_id
from shunt.core.money import Money, RoundingMode
from shunt.domain.enums import AdjustmentReason, ChargeKind

from .charges import ChargeLine

__all__ = ["Adjustment", "AdjustmentSet", "adjustment_lines"]


@dataclass(frozen=True, slots=True)
class Adjustment:
    """One amount added to, or taken off, an invoice."""

    code: str
    amount: Money
    reason: AdjustmentReason = AdjustmentReason.REBILL
    description: str = ""
    applies_on: date | None = None
    account_id: str = ""
    reference: str = ""
    taxable: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "code", normalise_id(self.code, "adjustment code"))
        if self.account_id:
            object.__setattr__(self, "account_id", normalise_id(self.account_id, "account id"))

    @property
    def is_credit(self) -> bool:
        return self.amount.is_negative

    @property
    def signed_amount(self) -> Money:
        return self.amount

    def describe(self) -> str:
        return f"{self.code} {self.reason.label} {self.amount.format()}"


class AdjustmentSet:
    """Adjustments waiting to be placed on a bill."""

    __slots__ = ("_items",)

    def __init__(self, items: Iterable[Adjustment] = ()) -> None:
        self._items: list[Adjustment] = list(items)

    def add(self, adjustment: Adjustment) -> Adjustment:
        self._items.append(adjustment)
        return adjustment

    def for_account(self, account_id: str) -> tuple[Adjustment, ...]:
        wanted = normalise_id(account_id, "account id")
        return tuple(item for item in self._items if not item.account_id or item.account_id == wanted)

    def between(self, start: date, end: date) -> tuple[Adjustment, ...]:
        return tuple(
            item
            for item in self._items
            if item.applies_on is None or start <= item.applies_on < end
        )

    def total(self, currency: str = "USD") -> Money:
        total = Money.zero(currency)
        for item in self._items:
            total = total + item.amount
        return total

    @property
    def items(self) -> tuple[Adjustment, ...]:
        return tuple(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def __iter__(self):
        return iter(self._items)


def adjustment_lines(
    adjustments: Sequence[Adjustment],
    start_at: int = 1,
    rounding: str = RoundingMode.HALF_EVEN,
    currency: str = "USD",
) -> tuple[ChargeLine, ...]:
    """Turn adjustments into numbered charge lines."""

    lines: list[ChargeLine] = []
    for offset, adjustment in enumerate(adjustments):
        if adjustment.amount.currency != currency:
            raise BillingError(
                "adjustment is in a different currency to the invoice",
                code=adjustment.code,
                expected=currency,
                found=adjustment.amount.currency,
            )
        lines.append(
            ChargeLine(
                sequence=start_at + offset,
                code=adjustment.code,
                kind=ChargeKind.ADJUSTMENT,
                description=adjustment.description or adjustment.reason.label,
                amount=adjustment.amount.rounded(rounding),
                detail=(adjustment.reference,) if adjustment.reference else (),
                tax_exempt=not adjustment.taxable,
            )
        )
    return tuple(lines)
