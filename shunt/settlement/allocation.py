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

from ..errors import SettlementError
from ..units import Quantity, Unit, to_decimal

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
        wanted = site_id.strip().upper()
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

    The weights are computed once and the last site absorbs the rounding
    difference, so the allocated amounts always add back to the residual
    exactly rather than to within a fraction of a kilowatt-hour.
    """

    if not metered:
        raise SettlementError("no sites to allocate across")
    profiled_set = {site.strip().upper() for site in profiled}
    keys = [site.strip().upper() for site in metered]

    if basis is AllocationBasis.EQUAL:
        weights = {key: Decimal(1) for key in keys}
    elif basis is AllocationBasis.PROFILED_ONLY:
        weights = {key: (Decimal(1) if key in profiled_set else Decimal(0)) for key in keys}
    else:
        weights = {key: to_decimal(metered[site].value) for key, site in zip(keys, metered)}

    total_weight = sum(weights.values(), Decimal(0))
    if total_weight == 0:
        zero = Quantity.zero(residual.unit)
        shares = tuple(
            SiteShare(key, metered[site], zero, key in profiled_set) for key, site in zip(keys, metered)
        )
        return AllocationResult(shares, residual, basis, residual)

    shares: list[SiteShare] = []
    running = Decimal(0)
    for index, (key, site) in enumerate(zip(keys, metered)):
        if index == len(keys) - 1:
            portion = residual.value - running
        else:
            portion = residual.value * weights[key] / total_weight
            running += portion
        shares.append(
            SiteShare(
                site_id=key,
                metered=metered[site],
                allocated=Quantity(portion, residual.unit),
                profiled=key in profiled_set,
            )
        )
    return AllocationResult(tuple(shares), residual, basis, Quantity.zero(residual.unit))
