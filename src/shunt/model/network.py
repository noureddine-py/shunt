"""The distribution network: substations, feeders and loss factors.

Energy metered at a customer's terminals is not the energy the utility bought
on their behalf — losses in the wires between the two are real and are settled
for.  The network model holds the factors that scale one to the other.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from shunt.core.errors import DataError, SettlementError
from shunt.core.identity import normalise_id
from shunt.core.registry import Registry
from shunt.core.units import to_decimal

from .enums import ServiceVoltage

__all__ = ["Substation", "Feeder", "LossFactors", "NetworkModel"]


@dataclass(frozen=True, slots=True)
class Substation:
    """A point at which energy enters the distribution network."""

    substation_id: str
    name: str = ""
    voltage: ServiceVoltage = ServiceVoltage.SUBTRANSMISSION

    def __post_init__(self) -> None:
        object.__setattr__(self, "substation_id", normalise_id(self.substation_id, "substation id"))


@dataclass(frozen=True, slots=True)
class Feeder:
    """A circuit leaving a substation, with the sites hanging off it.

    ``loss_percent`` is ``None`` when the feeder's own losses have not been
    measured.  That is not the same as zero: the sites on it then settle at
    the loss percentage for their voltage, not at none at all.
    """

    feeder_id: str
    substation_id: str
    name: str = ""
    nominal_voltage: ServiceVoltage = ServiceVoltage.PRIMARY
    #: Distribution loss on this feeder, as a percentage of delivered energy.
    loss_percent: Decimal | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "feeder_id", normalise_id(self.feeder_id, "feeder id"))
        object.__setattr__(self, "substation_id", normalise_id(self.substation_id, "substation id"))
        if self.loss_percent is None:
            return
        loss = to_decimal(self.loss_percent)
        if not -100 < loss < 100:
            raise DataError("feeder loss percent is out of range", feeder_id=self.feeder_id, value=str(loss))
        object.__setattr__(self, "loss_percent", loss)

    @property
    def loss_factor(self) -> Decimal | None:
        """The multiplier that grosses delivered energy up to network energy.

        ``None`` when the feeder has no loss figure of its own.
        """

        if self.loss_percent is None:
            return None
        return Decimal(1) + self.loss_percent / Decimal(100)


@dataclass(frozen=True, slots=True)
class LossFactors:
    """Loss percentages by the voltage a site takes supply at."""

    by_voltage: tuple[tuple[ServiceVoltage, Decimal], ...] = field(default_factory=tuple)
    default_percent: Decimal = Decimal("0")

    def __post_init__(self) -> None:
        object.__setattr__(self, "default_percent", to_decimal(self.default_percent))
        normalised = tuple((voltage, to_decimal(value)) for voltage, value in self.by_voltage)
        voltages = [voltage for voltage, _ in normalised]
        if len(voltages) != len(set(voltages)):
            raise DataError("duplicate voltage in the loss factor table")
        object.__setattr__(self, "by_voltage", normalised)

    def percent_for(self, voltage: ServiceVoltage) -> Decimal:
        for member, value in self.by_voltage:
            if member is voltage:
                return value
        return self.default_percent

    def factor_for(self, voltage: ServiceVoltage) -> Decimal:
        return Decimal(1) + self.percent_for(voltage) / Decimal(100)


class NetworkModel:
    """Substations, feeders and the loss table, with the lookups on top."""

    __slots__ = ("substations", "feeders", "losses")

    def __init__(
        self,
        substations: Registry[str, Substation] | None = None,
        feeders: Registry[str, Feeder] | None = None,
        losses: LossFactors | None = None,
    ) -> None:
        self.substations = substations or Registry[str, Substation]("substation")
        self.feeders = feeders or Registry[str, Feeder]("feeder")
        self.losses = losses or LossFactors()

    def add_substation(self, substation: Substation) -> Substation:
        return self.substations.add(substation.substation_id, substation)

    def add_feeder(self, feeder: Feeder) -> Feeder:
        if feeder.substation_id not in self.substations:
            raise SettlementError(
                "feeder names an unknown substation",
                feeder_id=feeder.feeder_id,
                substation_id=feeder.substation_id,
            )
        return self.feeders.add(feeder.feeder_id, feeder)

    def feeders_of(self, substation_id: str) -> tuple[Feeder, ...]:
        wanted = normalise_id(substation_id, "substation id")
        return tuple(feeder for feeder in self.feeders if feeder.substation_id == wanted)

    def loss_factor_for(self, feeder_id: str | None, voltage: ServiceVoltage) -> Decimal:
        """Feeder-specific losses when known, otherwise the voltage default.

        "Known" means the feeder is in the model *and* has a loss figure: a
        feeder listed without one defers to the voltage table like a site
        with no feeder at all.
        """

        if feeder_id:
            feeder = self.feeders.get(normalise_id(feeder_id, "feeder id"))
            if feeder is not None and feeder.loss_factor is not None:
                return feeder.loss_factor
        return self.losses.factor_for(voltage)

    def describe(self) -> str:
        return f"{len(self.substations)} substations, {len(self.feeders)} feeders"
