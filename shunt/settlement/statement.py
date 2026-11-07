"""Settlement statements.

A statement is the published result of a settlement run: what a supply point
delivered, how it was shared out, and a fingerprint of the inputs so that a
later run can be shown to have used the same data.  Statements are immutable;
a corrected run produces a new one with a higher version.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from ..core.hashing import short_fingerprint
from ..core.identity import normalise_id
from ..errors import SettlementError
from ..units import Quantity, Unit
from .allocation import AllocationBasis, AllocationResult, allocate_residual
from .reconcile import ReconciliationResult, reconcile

__all__ = ["SettlementStatement", "build_statement"]


@dataclass(frozen=True, slots=True)
class SettlementStatement:
    """One supply point, one period, one published set of figures."""

    statement_id: str
    feeder_id: str
    start_on: date
    end_on: date
    reconciliation: ReconciliationResult
    allocation: AllocationResult
    version: int = 1
    generated_on: date | None = None
    notes: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        object.__setattr__(self, "feeder_id", normalise_id(self.feeder_id, "feeder id"))
        if self.end_on <= self.start_on:
            raise SettlementError("settlement period is empty", statement_id=self.statement_id)
        if self.version < 1:
            raise SettlementError("statement version starts at one", statement_id=self.statement_id)

    @property
    def days(self) -> int:
        return (self.end_on - self.start_on).days

    @property
    def delivered(self) -> Quantity:
        return self.reconciliation.delivered

    @property
    def residual(self) -> Quantity:
        return self.reconciliation.residual

    @property
    def is_publishable(self) -> bool:
        """A statement outside tolerance is investigated, not published."""

        return self.reconciliation.within_tolerance and self.allocation.is_balanced

    @property
    def site_count(self) -> int:
        return len(self.allocation.shares)

    def settled_for(self, site_id: str) -> Quantity:
        share = self.allocation.share_for(site_id)
        if share is None:
            raise SettlementError("site is not in this statement", site_id=site_id)
        return share.settled

    def fingerprint(self) -> str:
        return short_fingerprint(
            self.feeder_id,
            self.start_on,
            self.end_on,
            self.delivered.value,
            tuple((share.site_id, share.metered.value) for share in self.allocation.shares),
        )

    def superseded_by(self, notes: str = "") -> SettlementStatement:
        """The next version of this statement, before its figures are replaced."""

        return SettlementStatement(
            statement_id=self.statement_id,
            feeder_id=self.feeder_id,
            start_on=self.start_on,
            end_on=self.end_on,
            reconciliation=self.reconciliation,
            allocation=self.allocation,
            version=self.version + 1,
            generated_on=self.generated_on,
            notes=self.notes + ((notes,) if notes else ()),
        )

    def describe(self) -> str:
        return (
            f"{self.statement_id} v{self.version} {self.feeder_id} "
            f"{self.start_on.isoformat()}..{self.end_on.isoformat()}: {self.reconciliation.describe()}"
        )


def build_statement(
    feeder_id: str,
    start_on: date,
    end_on: date,
    delivered: Quantity,
    site_totals: Mapping[str, Quantity],
    loss_factors: Mapping[str, Decimal] | None = None,
    basis: AllocationBasis = AllocationBasis.CONSUMPTION,
    tolerance: object = "0.005",
    profiled: tuple[str, ...] = (),
    generated_on: date | None = None,
) -> SettlementStatement:
    """Reconcile a supply point and allocate whatever did not reconcile."""

    if not site_totals:
        raise SettlementError("a statement needs at least one site", feeder_id=feeder_id)
    result = reconcile(delivered, site_totals, loss_factors, tolerance)
    allocation = allocate_residual(result.residual, site_totals, basis, profiled)
    statement_id = f"SET-{normalise_id(feeder_id, 'feeder id')}-{start_on.strftime('%Y%m%d')}"
    return SettlementStatement(
        statement_id=statement_id,
        feeder_id=feeder_id,
        start_on=start_on,
        end_on=end_on,
        reconciliation=result,
        allocation=allocation,
        generated_on=generated_on or end_on,
    )


def total_settled(statement: SettlementStatement) -> Quantity:
    """Everything the statement settled, including the allocated residual."""

    total = Quantity.zero(Unit.KWH)
    for share in statement.allocation.shares:
        total = total + share.settled
    return total
