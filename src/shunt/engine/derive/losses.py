"""Distribution losses.

Energy metered at a customer's terminals is less than the energy that had to
be bought at the grid supply point to serve them.  The difference is losses,
and settlement is done on the grossed-up figure while billing is done on the
metered one.  Keeping the two apart is the whole job of this module.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from shunt.core.errors import SettlementError
from shunt.core.units import Quantity, to_decimal
from shunt.domain.enums import ServiceVoltage
from shunt.domain.network import NetworkModel
from shunt.domain.site import Site
from shunt.engine.series.frame import IntervalSeries

__all__ = ["LossResult", "loss_factor_for_site", "gross_up", "gross_up_series", "loss_energy"]


@dataclass(frozen=True, slots=True)
class LossResult:
    """Delivered energy, the losses on top of it, and the network total."""

    delivered: Quantity
    losses: Quantity
    factor: Decimal

    @property
    def network(self) -> Quantity:
        return self.delivered + self.losses

    @property
    def loss_percent(self) -> Decimal:
        return (self.factor - Decimal(1)) * Decimal(100)

    def describe(self) -> str:
        return (
            f"delivered {self.delivered.format()} + losses {self.losses.format()} "
            f"= {self.network.format()} (x{self.factor})"
        )


def loss_factor_for_site(site: Site, network: NetworkModel | None = None) -> Decimal:
    """The multiplier that takes this site's metered energy to network energy."""

    if network is None:
        return Decimal(1)
    return network.loss_factor_for(site.feeder_id or None, site.voltage)


def gross_up(delivered: Quantity, factor: object) -> LossResult:
    """Apply a loss factor to a delivered quantity."""

    multiplier = to_decimal(factor)
    if multiplier <= 0:
        raise SettlementError("loss factor must be positive", value=str(multiplier))
    grossed = delivered * multiplier
    return LossResult(delivered=delivered, losses=grossed - delivered, factor=multiplier)


def gross_up_series(series: IntervalSeries, factor: object) -> IntervalSeries:
    """Apply a loss factor to every interval, keeping quality untouched."""

    multiplier = to_decimal(factor)
    if multiplier <= 0:
        raise SettlementError("loss factor must be positive", value=str(multiplier))
    return series.with_values((value * multiplier for value in series.values), series.qualities)


def loss_energy(delivered: Quantity, voltage: ServiceVoltage, network: NetworkModel) -> Quantity:
    """The losses a site at ``voltage`` contributes, using the network table."""

    factor = network.losses.factor_for(voltage)
    return gross_up(delivered, factor).losses
