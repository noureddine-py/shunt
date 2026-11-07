"""The rating engine.

Rating takes a set of *determinants* — the measured quantities a tariff is
priced on — and a tariff version, and produces charge lines.  It deliberately
knows nothing about where the determinants came from: interval data, register
reads and settlement profiles all reduce to the same shape before they get
here, which is why the same engine rates a domestic meter and a factory.

A billing period may span more than one tariff version.  The caller asks for
one :class:`RatingResult` per :class:`~shunt.engine.tariff.schedule.RateSpan` and adds
them together, which is what :func:`rate_period` does.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal

from shunt.core.errors import RatingError
from shunt.core.money import Money
from shunt.core.timeutil import TimeZoneSpec
from shunt.core.units import Quantity, Unit, to_decimal
from shunt.domain.calendar import FLAT_PERIOD
from shunt.domain.enums import ChargeKind
from shunt.domain.quality import Quality, worst
from shunt.domain.tariff import (
    BlockEnergyCharge,
    DemandCharge,
    EnergyCharge,
    ExportCredit,
    FixedCharge,
    MinimumCharge,
    RateComponent,
    ReactiveCharge,
    TariffVersion,
)
from shunt.engine.derive.demand import DemandResult, billing_demand

from .components import (
    RatedCharge,
    apply_minimum,
    price_blocks,
    price_demand,
    price_energy,
    price_export,
    price_fixed,
    price_reactive,
)
from .proration import ProrationBasis, ProrationFactor, month_length
from .schedule import RateSpan

__all__ = ["Determinants", "RatingContext", "RatingResult", "rate_version", "rate_period"]


@dataclass(frozen=True, slots=True)
class Determinants:
    """The measured quantities a tariff version is priced against."""

    days: int
    energy: tuple[tuple[str, Quantity], ...] = field(default_factory=tuple)
    export: tuple[tuple[str, Quantity], ...] = field(default_factory=tuple)
    demand: tuple[tuple[str, DemandResult], ...] = field(default_factory=tuple)
    overall_demand: DemandResult | None = None
    reactive: Quantity | None = None
    quality: Quality = Quality.ACTUAL

    def __post_init__(self) -> None:
        if self.days < 0:
            raise RatingError("determinants cover a negative number of days", days=self.days)

    @classmethod
    def flat(
        cls,
        days: int,
        energy: Quantity,
        quality: Quality = Quality.ACTUAL,
        **extra: object,
    ) -> Determinants:
        """Determinants for a tariff with no time-of-use structure."""

        return cls(days=days, energy=((FLAT_PERIOD, energy),), quality=quality, **extra)  # type: ignore[arg-type]

    @property
    def periods(self) -> tuple[str, ...]:
        return tuple(period for period, _ in self.energy)

    def total_energy(self) -> Quantity:
        total = Quantity.zero(Unit.KWH)
        for _, quantity in self.energy:
            total = total + quantity
        return total

    def total_export(self) -> Quantity:
        total = Quantity.zero(Unit.KWH)
        for _, quantity in self.export:
            total = total + quantity
        return total

    def energy_for(self, period: str | None) -> Quantity:
        """Energy in one period, or the whole period total when ``None``."""

        if period is None:
            return self.total_energy()
        for name, quantity in self.energy:
            if name == period:
                return quantity
        raise RatingError("no energy determinant for this period", period=period, known=list(self.periods))

    def export_for(self, period: str | None) -> Quantity:
        if period is None:
            return self.total_export()
        for name, quantity in self.export:
            if name == period:
                return quantity
        return Quantity.zero(Unit.KWH)

    def demand_for(self, period: str | None) -> DemandResult | None:
        if period is None:
            return self.overall_demand
        for name, result in self.demand:
            if name == period:
                return result
        return None

    def has_period(self, period: str) -> bool:
        return period in self.periods

    def scaled(self, factor: object) -> Determinants:
        """A copy with every energy quantity scaled, used when splitting spans."""

        return Determinants(
            days=self.days,
            energy=tuple((period, quantity * factor) for period, quantity in self.energy),
            export=tuple((period, quantity * factor) for period, quantity in self.export),
            demand=self.demand,
            overall_demand=self.overall_demand,
            reactive=self.reactive * factor if self.reactive is not None else None,
            quality=self.quality,
        )

    def describe(self) -> str:
        parts = [f"{self.days} days", self.total_energy().format()]
        if self.overall_demand is not None:
            parts.append(f"peak {self.overall_demand.billing_kw} kW")
        return ", ".join(parts)


@dataclass(frozen=True, slots=True)
class RatingContext:
    """Everything the engine needs that is not a measured quantity."""

    currency: str = "USD"
    zone: TimeZoneSpec | None = None
    proration_basis: ProrationBasis = ProrationBasis.NOMINAL_DAYS
    nominal_days: int = 30
    demand_history_kw: tuple[Decimal, ...] = field(default_factory=tuple)
    contract_demand_kw: Decimal | None = None
    ratchet_percent: Decimal | None = None
    #: The billing period being rated: its length and first day. Without them
    #: the days rated are taken to be the whole period.
    period_days: int | None = None
    period_start: date | None = None

    def proration(self, days: int) -> ProrationFactor:
        return ProrationFactor(days, self.nominal_days, self.proration_basis)

    def fixed_charge_factor(self, days: int, covered_days: int) -> ProrationFactor:
        """The part of a per-period fixed charge earned by ``days`` of the period.

        ``covered_days`` is how many days of the billing period are being rated
        in all, across every span. When that is the whole period the charge is
        billed exactly once, shared between the spans by days. Only a period
        the agreement covers in part (a move-in or move-out) is prorated by the
        policy in ``proration_basis``.
        """

        whole = self.period_days is None or covered_days >= self.period_days
        basis = self.proration_basis
        if whole or basis is ProrationBasis.NONE:
            return ProrationFactor(days, max(covered_days, 1), ProrationBasis.BILLING_PERIOD)
        if basis is ProrationBasis.CALENDAR_DAYS and self.period_start is not None:
            return ProrationFactor(days, month_length(self.period_start), basis)
        if basis is ProrationBasis.BILLING_PERIOD and self.period_days is not None:
            return ProrationFactor(days, self.period_days, basis)
        return ProrationFactor(days, self.nominal_days, ProrationBasis.NOMINAL_DAYS)


@dataclass(frozen=True, slots=True)
class RatingResult:
    """The charges produced for one span, and how they were arrived at."""

    charges: tuple[RatedCharge, ...]
    determinants: Determinants
    currency: str = "USD"
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def subtotal(self) -> Money:
        total = Money.zero(self.currency)
        for charge in self.charges:
            total = total + charge.signed_amount
        return total

    @property
    def quality(self) -> Quality:
        return worst((charge.quality for charge in self.charges), self.determinants.quality)

    def of_kind(self, kind: ChargeKind) -> tuple[RatedCharge, ...]:
        return tuple(charge for charge in self.charges if charge.kind is kind)

    def merged_with(self, other: RatingResult) -> RatingResult:
        if other.currency != self.currency:
            raise RatingError("cannot merge results in different currencies")
        return RatingResult(
            charges=self.charges + other.charges,
            determinants=self.determinants,
            currency=self.currency,
            notes=self.notes + other.notes,
        )

    def describe(self) -> str:
        return f"{len(self.charges)} charges, {self.subtotal.format()}"


def _price_component(
    component: RateComponent,
    determinants: Determinants,
    context: RatingContext,
    share: Decimal = Decimal(1),
    covered_days: int | None = None,
) -> tuple[RatedCharge, ...]:
    """Price one component.

    ``share`` is this span's fraction of the billing period's days. Anything
    the tariff states per billing period, rather than per day or per unit, is
    scaled by it, so a period cut in two by a rate change is not charged it
    twice: the demand charge, and the thresholds of a period-basis block.
    """

    quality = determinants.quality

    if isinstance(component, FixedCharge):
        covered = covered_days if covered_days is not None else determinants.days
        factor = context.fixed_charge_factor(determinants.days, covered)
        return (price_fixed(component, determinants.days, factor, quality),)

    if isinstance(component, BlockEnergyCharge):
        quantity = determinants.energy_for(component.period)
        return price_blocks(component, quantity, determinants.days, quality, share)

    if isinstance(component, EnergyCharge):
        quantity = determinants.energy_for(component.period)
        if quantity.is_zero:
            return ()
        return (price_energy(component, quantity, quality),)

    if isinstance(component, DemandCharge):
        measured = determinants.demand_for(component.period)
        if measured is None:
            raise RatingError(
                "tariff charges for demand but no demand was determined",
                code=component.code,
                period=component.period,
            )
        resolved = billing_demand(
            measured,
            history_kw=context.demand_history_kw,
            ratchet_percent=component.ratchet_percent or context.ratchet_percent,
            minimum_kw=component.minimum_kw,
            contract_kw=context.contract_demand_kw,
        )
        charge = price_demand(component, resolved.billing_kw, resolved.measured_kw, quality)
        if share != 1:
            charge = replace(charge, amount=charge.amount * share).with_detail(
                f"prorated to {determinants.days} days of the period ({share:.6f})"
            )
        return (charge.with_detail(*resolved.notes),)

    if isinstance(component, ReactiveCharge):
        if determinants.reactive is None:
            return ()
        priced = price_reactive(component, determinants.total_energy(), determinants.reactive, quality)
        return (priced,) if priced is not None else ()

    if isinstance(component, ExportCredit):
        quantity = determinants.export_for(component.period)
        if quantity.is_zero:
            return ()
        return (price_export(component, quantity, quality),)

    if isinstance(component, MinimumCharge):
        return ()

    raise RatingError("no pricing rule for this component", code=component.code, type=type(component).__name__)


def rate_version(
    version: TariffVersion,
    determinants: Determinants,
    context: RatingContext | None = None,
    share: object = 1,
    covered_days: int | None = None,
) -> RatingResult:
    """Price every component of one tariff version.

    ``share`` is the fraction of the billing period these determinants cover,
    and ``covered_days`` the days of the period rated across all spans;
    :func:`rate_period` passes both when a rate change splits the period.
    """

    portion = to_decimal(share)
    if not 0 < portion <= 1:
        raise RatingError("a span's share of the period must be in (0, 1]", share=str(portion))
    settings = context or RatingContext(currency=version.currency)
    charges: list[RatedCharge] = []
    notes: list[str] = []
    for component in version.components:
        charges.extend(
            _price_component(component, determinants, settings, portion, covered_days)
        )
    minimum = version.minimum
    if minimum is not None:
        top_up = apply_minimum(minimum, charges, settings.currency)
        if top_up is not None:
            charges.append(top_up)
            notes.append("minimum charge applied")
    return RatingResult(tuple(charges), determinants, settings.currency, tuple(notes))


def rate_period(
    spans: Sequence[RateSpan],
    determinants_by_span: Mapping[int, Determinants] | Iterable[Determinants],
    context: RatingContext | None = None,
) -> RatingResult:
    """Rate several spans and merge the results.

    Each span gets its own determinants because a tariff change mid-period
    splits the energy as well as the rates.  The minimum charge of the *last*
    version in the period is the one that governs, which is the common
    regulatory rule: a customer is not charged two monthly minimums because
    their tariff changed on the 15th.
    """

    if not spans:
        raise RatingError("no spans to rate")
    if isinstance(determinants_by_span, Mapping):
        supplied = [determinants_by_span[index] for index in range(len(spans))]
    else:
        supplied = list(determinants_by_span)
    if len(supplied) != len(spans):
        raise RatingError(
            "one set of determinants is needed per span",
            spans=len(spans),
            determinants=len(supplied),
        )

    settings = context or RatingContext(currency=spans[0].version.currency)
    charges: list[RatedCharge] = []
    notes: list[str] = []
    total_days = sum(span.days for span in spans)
    for span, determinants in zip(spans, supplied):
        share = Decimal(span.days) / Decimal(total_days) if len(spans) > 1 else Decimal(1)
        result = rate_version(span.version, determinants, settings, share, total_days)
        charges.extend(charge for charge in result.charges if charge.kind is not ChargeKind.MINIMUM)
        if len(spans) > 1:
            notes.append(f"rated {span.describe()}")

    combined = Determinants(
        days=sum(span.days for span in spans),
        energy=_merge_quantities(supplied, "energy"),
        export=_merge_quantities(supplied, "export"),
        demand=supplied[-1].demand,
        overall_demand=supplied[-1].overall_demand,
        reactive=_merge_reactive(supplied),
        quality=worst(item.quality for item in supplied),
    )
    minimum = spans[-1].version.minimum
    if minimum is not None:
        top_up = apply_minimum(minimum, charges, settings.currency)
        if top_up is not None:
            charges.append(top_up)
            notes.append("minimum charge applied")
    return RatingResult(tuple(charges), combined, settings.currency, tuple(notes))


def _merge_quantities(items: Sequence[Determinants], attribute: str) -> tuple[tuple[str, Quantity], ...]:
    totals: dict[str, Quantity] = {}
    order: list[str] = []
    for item in items:
        for period, quantity in getattr(item, attribute):
            if period not in totals:
                totals[period] = Quantity.zero(quantity.unit)
                order.append(period)
            totals[period] = totals[period] + quantity
    return tuple((period, totals[period]) for period in order)


def _merge_reactive(items: Sequence[Determinants]) -> Quantity | None:
    values = [item.reactive for item in items if item.reactive is not None]
    if not values:
        return None
    total = Quantity.zero(values[0].unit)
    for value in values:
        total = total + value
    return total
