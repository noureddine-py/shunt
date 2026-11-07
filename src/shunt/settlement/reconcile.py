"""Reconciling metered energy against what the network delivered.

The question settlement answers is simple to state and awkward to satisfy: of
the energy that entered a feeder, how much can be accounted for by customers?
The gap is unaccounted-for energy — theft, unmetered supply, meter error and
losses that the loss factors did not capture.  A run that cannot explain the
gap inside tolerance is a run that should not be published.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal

from shunt.core.errors import SettlementError
from shunt.core.units import Quantity, Unit, to_decimal

__all__ = ["ReconciliationResult", "reconcile", "loss_adjusted_total"]


@dataclass(frozen=True, slots=True)
class ReconciliationResult:
    """What entered the network, what was accounted for, and the difference."""

    delivered: Quantity
    accounted: Quantity
    tolerance: Decimal
    losses: Quantity = field(default_factory=lambda: Quantity.zero(Unit.KWH))

    @property
    def residual(self) -> Quantity:
        """Positive when more energy entered than customers can account for."""

        return self.delivered - (self.accounted + self.losses)

    @property
    def residual_share(self) -> Decimal | None:
        """The residual as a fraction of what was delivered.

        ``None`` when nothing was delivered but something is left over: that
        is not a small residual, it is one with no denominator, and calling it
        zero is how a feeder whose supply-point meter read nothing passed as
        perfectly reconciled.
        """

        if self.delivered.is_zero:
            return Decimal(0) if self.residual.is_zero else None
        return self.residual.value / self.delivered.value

    @property
    def within_tolerance(self) -> bool:
        share = self.residual_share
        return share is not None and abs(share) <= self.tolerance

    def describe_share(self) -> str:
        share = self.residual_share
        return "undefined, nothing delivered" if share is None else f"{share:.4%}"

    @property
    def is_shortfall(self) -> bool:
        """True when customers were metered for more than the network delivered."""

        return self.residual.is_negative

    def describe(self) -> str:
        verdict = "within tolerance" if self.within_tolerance else "OUT OF TOLERANCE"
        return (
            f"delivered {self.delivered.format()}, accounted {self.accounted.format()}, "
            f"residual {self.residual.format()} ({self.describe_share()}) — {verdict}"
        )


def loss_adjusted_total(
    site_totals: Mapping[str, Quantity],
    loss_factors: Mapping[str, Decimal] | None = None,
) -> Quantity:
    """Gross each site up by its own loss factor and add the results."""

    total = Quantity.zero(Unit.KWH)
    for site_id, quantity in site_totals.items():
        factor = to_decimal((loss_factors or {}).get(site_id, 1))
        if factor <= 0:
            raise SettlementError("loss factor must be positive", site_id=site_id, value=str(factor))
        total = total + quantity * factor
    return total


def reconcile(
    delivered: Quantity,
    site_totals: Mapping[str, Quantity],
    loss_factors: Mapping[str, Decimal] | None = None,
    tolerance: object = "0.005",
) -> ReconciliationResult:
    """Compare a supply-point total against the sites behind it."""

    limit = to_decimal(tolerance)
    if limit < 0:
        raise SettlementError("tolerance must not be negative", value=str(limit))
    if delivered.is_negative:
        raise SettlementError(
            "delivered energy must not be negative",
            value=str(delivered.value),
            hint="a supply-point meter reading backwards is usually wired or scaled wrongly",
        )
    accounted = Quantity.zero(delivered.unit)
    for quantity in site_totals.values():
        accounted = accounted + quantity
    grossed = loss_adjusted_total(site_totals, loss_factors)
    return ReconciliationResult(
        delivered=delivered,
        accounted=accounted,
        tolerance=limit,
        losses=grossed - accounted,
    )
