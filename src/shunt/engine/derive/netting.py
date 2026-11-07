"""Netting import against export.

A site with generation both takes energy from the network and gives some
back.  What the customer is billed for depends on the netting policy in force,
and the choice moves real money: netting inside each interval bills the
customer for what they actually drew, while netting over a whole period lets
midday export pay for evening import at the retail rate.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum

from shunt.core.errors import DataError, SeriesError
from shunt.core.units import Quantity, Unit
from shunt.domain.quality import Quality
from shunt.engine.series.frame import IntervalSeries
from shunt.engine.series.ops import align

__all__ = ["NettingPolicy", "NetPosition", "net_series", "net_totals"]


class NettingPolicy(Enum):
    """How import and export are set against each other."""

    GROSS = ("gross", ("none", "separate"))
    INTERVAL = ("interval", ("instantaneous", "per_interval"))
    PERIOD = ("period", ("billing_period", "monthly"))

    def __init__(self, label: str, aliases: tuple[str, ...]) -> None:
        self.label = label
        self.aliases = aliases

    @classmethod
    def parse(cls, text: str) -> NettingPolicy:
        wanted = str(text).strip().lower().replace("-", "_")
        for member in cls:
            if member.label == wanted or wanted in member.aliases:
                return member
        raise DataError("unknown netting policy", value=text)

    @property
    def nets_within_interval(self) -> bool:
        return self is NettingPolicy.INTERVAL


@dataclass(frozen=True, slots=True)
class NetPosition:
    """What a site imported and exported once the policy has been applied."""

    imported: Quantity
    exported: Quantity
    policy: NettingPolicy
    quality: Quality = Quality.ACTUAL

    @property
    def net(self) -> Quantity:
        """Positive when the site is a net consumer."""

        return self.imported - self.exported

    @property
    def is_net_exporter(self) -> bool:
        return self.exported > self.imported

    def describe(self) -> str:
        return (
            f"import {self.imported.format()} / export {self.exported.format()} "
            f"({self.policy.label}, {self.quality.label})"
        )


def net_series(
    import_series: IntervalSeries,
    export_series: IntervalSeries,
    policy: NettingPolicy = NettingPolicy.GROSS,
) -> tuple[IntervalSeries, IntervalSeries]:
    """Return the billable import and export series under ``policy``.

    Under :data:`NettingPolicy.GROSS` both series pass through untouched.
    Under :data:`NettingPolicy.INTERVAL` each interval keeps only the side it
    was net on.  :data:`NettingPolicy.PERIOD` is not an interval operation and
    is applied by :func:`net_totals` instead, so it is rejected here.
    """

    if policy is NettingPolicy.PERIOD:
        raise SeriesError("period netting is applied to totals, not to intervals")
    if policy is NettingPolicy.GROSS:
        return import_series, export_series
    left, right = align(import_series, export_series)
    imports: list[Decimal] = []
    exports: list[Decimal] = []
    qualities: list[Quality] = []
    for taken, given, left_quality, right_quality in zip(
        left.values, right.values, left.qualities, right.qualities
    ):
        balance = taken - given
        imports.append(balance if balance > 0 else Decimal(0))
        exports.append(-balance if balance < 0 else Decimal(0))
        qualities.append(left_quality.combine(right_quality))
    return (
        left.with_values(imports, qualities),
        right.with_values(exports, qualities),
    )


def net_totals(
    import_series: IntervalSeries,
    export_series: IntervalSeries,
    policy: NettingPolicy = NettingPolicy.GROSS,
) -> NetPosition:
    """The billable import and export totals for a period."""

    if import_series.unit is not export_series.unit:
        raise SeriesError(
            "import and export must be measured in the same unit",
            left=import_series.unit.symbol,
            right=export_series.unit.symbol,
        )
    unit: Unit = import_series.unit
    if policy is NettingPolicy.PERIOD:
        left, right = align(import_series, export_series)
        taken = left.billable_total()
        given = right.billable_total()
        balance = taken - given
        quality = left.worst_quality().combine(right.worst_quality())
        if balance.value >= 0:
            return NetPosition(balance, Quantity.zero(unit), policy, quality)
        return NetPosition(Quantity.zero(unit), -balance, policy, quality)
    billable_import, billable_export = net_series(import_series, export_series, policy)
    quality = billable_import.worst_quality().combine(billable_export.worst_quality())
    return NetPosition(
        billable_import.billable_total(),
        billable_export.billable_total(),
        policy,
        quality,
    )
