"""Allocating a residual across sites.

Settlement starts from a figure the network operator measured at the supply
point and a set of figures measured at, or modelled for, the customers behind
it.  The two never agree.  The difference — unaccounted-for energy — has to go
somewhere, and where it goes is a policy: spread by consumption, spread evenly,
or carried by the profiled sites only, on the argument that the metered ones
are the figures we actually trust.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum

from shunt.core.errors import SettlementError
from shunt.core.identity import normalise_id
from shunt.core.units import Quantity, Unit, to_decimal

__all__ = ["AllocationBasis", "SiteShare", "AllocationResult", "allocate_residual"]


class AllocationBasis(Enum):
    """How a residual is shared out."""

    CONSUMPTION = ("consumption", ("pro_rata", "energy"))
    EQUAL = ("equal", ("even", "flat"))
    PROFILED_ONLY = ("profiled_only", ("unmetered", "non_half_hourly"))

    def __init__(self, label: str, aliases: tuple[str, ...]) -> None:
        self.label = label
        self.aliases = aliases

    @classmethod
    def parse(cls, text: str) -> AllocationBasis:
        wanted = str(text).strip().lower().replace("-", "_")
        for member in cls:
            if member.label == wanted or wanted in member.aliases:
                return member
        raise SettlementError("unknown allocation basis", value=text)


@dataclass(frozen=True, slots=True)
class SiteShare:
    """One site's part of an allocation."""

    site_id: str
    metered: Quantity
    allocated: Quantity
    profiled: bool = False

    @property
    def settled(self) -> Quantity:
        return self.metered + self.allocated

    def describe(self) -> str:
        return f"{self.site_id}: {self.metered.format()} + {self.allocated.format()}"


@dataclass(frozen=True, slots=True)
class AllocationResult:
    """The shares and the residual they came from."""

    shares: tuple[SiteShare, ...]
    residual: Quantity
    basis: AllocationBasis
    unallocated: Quantity = field(default_factory=lambda: Quantity.zero(Unit.KWH))

    @property
    def allocated_total(self) -> Quantity:
        total = Quantity.zero(Unit.KWH)
        for share in self.shares:
            total = total + share.allocated
        return total

    @property
    def settled_total(self) -> Quantity:
        total = Quantity.zero(Unit.KWH)
        for share in self.shares:
            total = total + share.settled
        return total

    @property
    def is_balanced(self) -> bool:
        return self.unallocated.is_zero

    def share_for(self, site_id: str) -> SiteShare | None:
        wanted = normalise_id(site_id, "site id")
        for share in self.shares:
            if share.site_id == wanted:
                return share
        return None

    def describe(self) -> str:
        return (
            f"{self.basis.label}: {self.residual.format()} across {len(self.shares)} sites"
            + ("" if self.is_balanced else f", {self.unallocated.format()} unallocated")
        )


def allocate_residual(
    residual: Quantity,
    metered: Mapping[str, Quantity],
    basis: AllocationBasis = AllocationBasis.CONSUMPTION,
    profiled: Sequence[str] = (),
) -> AllocationResult:
    """Spread ``residual`` across sites according to ``basis``.

    The weights are computed once and the last site that carries a share
    absorbs the rounding difference, so the allocated amounts always add
    back to the residual exactly.  It has to be a site with a weight: on the
    profiled-only basis a metered site that happened to come last would
    otherwise be handed a sliver of a residual it is exempt from.

    On the consumption basis a site's weight is its metered energy, and a
    site that exported more than it imported has a weight of zero rather
    than a negative one.  A negative weight would hand it a share of the
    opposite sign and inflate everyone else's to compensate.
    """

    if not metered:
        raise SettlementError("no sites to allocate across")
    profiled_set = {normalise_id(site, "site id") for site in profiled}
    keys = [normalise_id(site, "site id") for site in metered]
    repeated = sorted({key for key in keys if keys.count(key) > 1})
    if repeated:
        raise SettlementError("a site appears more than once in the allocation", site_ids=repeated)

    if basis is AllocationBasis.EQUAL:
        weights = [Decimal(1) for _ in keys]
    elif basis is AllocationBasis.PROFILED_ONLY:
        weights = [Decimal(1) if key in profiled_set else Decimal(0) for key in keys]
    else:
        weights = [max(to_decimal(quantity.value), Decimal(0)) for quantity in metered.values()]

    total_weight = sum(weights, Decimal(0))
    zero = Quantity.zero(residual.unit)
    if total_weight == 0:
        unshared = tuple(
            SiteShare(key, quantity, zero, key in profiled_set) for key, quantity in zip(keys, metered.values())
        )
        return AllocationResult(unshared, residual, basis, residual)

    last_weighted = max(index for index, weight in enumerate(weights) if weight > 0)
    shares: list[SiteShare] = []
    running = Decimal(0)
    for index, (key, quantity) in enumerate(zip(keys, metered.values())):
        if index == last_weighted:
            portion = residual.value - running
        elif weights[index] == 0:
            portion = Decimal(0)
        else:
            portion = residual.value * weights[index] / total_weight
            running += portion
        shares.append(SiteShare(key, quantity, Quantity(portion, residual.unit), key in profiled_set))
    return AllocationResult(tuple(shares), residual, basis, zero)
