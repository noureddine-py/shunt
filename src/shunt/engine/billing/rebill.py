"""Rebilling.

When a bill turns out to have been wrong — a meter read was estimated and the
actual arrived later, a tariff was mis-assigned — the original invoice is not
edited.  It stays as it was issued, and the difference between it and the
corrected calculation becomes an adjustment on the next bill.  That is the
only way the ledger and the customer's copy of the bill stay in agreement.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from shunt.core.errors import BillingError
from shunt.core.money import Money
from shunt.domain.enums import AdjustmentReason

from .adjustments import Adjustment
from .invoice import Invoice

__all__ = ["Rebill", "rebill", "cancel_and_rebill"]


@dataclass(frozen=True, slots=True)
class Rebill:
    """The original invoice, the corrected one, and the difference between."""

    original: Invoice
    corrected: Invoice
    reason: AdjustmentReason = AdjustmentReason.REBILL
    note: str = ""

    def __post_init__(self) -> None:
        if self.original.account_id != self.corrected.account_id:
            raise BillingError(
                "a rebill must be for the same account",
                original=self.original.invoice_id,
                corrected=self.corrected.invoice_id,
            )
        if self.original.period.label != self.corrected.period.label:
            raise BillingError(
                "a rebill must cover the same period",
                original=self.original.period.label,
                corrected=self.corrected.period.label,
            )
        if self.original.currency != self.corrected.currency:
            raise BillingError("a rebill must be in the same currency")

    @property
    def difference(self) -> Money:
        """Positive when the customer was undercharged the first time."""

        return self.corrected.total - self.original.total

    @property
    def is_material(self) -> bool:
        return not self.difference.rounded().is_zero

    @property
    def favours_customer(self) -> bool:
        return self.difference.is_negative

    def adjustment(self, code: str = "REBILL", applies_on: date | None = None) -> Adjustment | None:
        """The line to carry onto the next bill, or ``None`` if nothing moved."""

        if not self.is_material:
            return None
        return Adjustment(
            code=code,
            amount=self.difference.rounded(),
            reason=self.reason,
            description=self.note or f"rebill of {self.original.invoice_id}",
            applies_on=applies_on,
            account_id=self.original.account_id,
            reference=self.original.invoice_id,
        )

    def describe(self) -> str:
        direction = "credit" if self.favours_customer else "charge"
        return (
            f"{self.original.invoice_id} -> {self.corrected.invoice_id}: "
            f"{direction} of {abs(self.difference).format()}"
        )


def rebill(
    original: Invoice,
    corrected: Invoice,
    reason: AdjustmentReason = AdjustmentReason.REBILL,
    note: str = "",
) -> Rebill:
    """Compare two calculations of the same period."""

    return Rebill(original, corrected, reason, note)


def cancel_and_rebill(
    original: Invoice,
    corrected: Invoice,
    applies_on: date | None = None,
) -> tuple[Adjustment, Adjustment]:
    """The two-line form: reverse the original in full, then rebill it.

    Some regulators require the reversal to be visible rather than netted, so
    this returns a credit for the whole original and a charge for the whole
    corrected amount instead of one difference line.
    """

    result = rebill(original, corrected)
    reversal = Adjustment(
        code="REVERSAL",
        amount=-original.total.rounded(),
        reason=AdjustmentReason.REBILL,
        description=f"reversal of {original.invoice_id}",
        applies_on=applies_on,
        account_id=original.account_id,
        reference=original.invoice_id,
    )
    recharge = Adjustment(
        code="REBILL",
        amount=corrected.total.rounded(),
        reason=result.reason,
        description=f"rebill of {original.period.label}",
        applies_on=applies_on,
        account_id=original.account_id,
        reference=corrected.invoice_id,
    )
    return reversal, recharge
