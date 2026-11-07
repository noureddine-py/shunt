"""Pricing the components of a tariff.

:mod:`shunt.domain.tariff` declares what a tariff charges for; this module
turns each declaration plus the measured determinants into a
:class:`RatedCharge`.  Nothing here reads a meter or knows about invoices — it
is the arithmetic layer between the two, and every function in it is pure.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from shunt.core.errors import RatingError
from shunt.core.money import Money, Rate
from shunt.core.units import Quantity, Unit, to_decimal
from shunt.domain.enums import ChargeKind
from shunt.domain.quality import Quality
from shunt.domain.tariff import (
    BlockEnergyCharge,
    DemandCharge,
    EnergyCharge,
    ExportCredit,
    FixedCharge,
    MinimumCharge,
    RateComponent,
    ReactiveCharge,
)

from .blocks import split_into_blocks
from .proration import ProrationFactor, daily_amount, prorate_amount

__all__ = [
    "RatedCharge",
    "price_fixed",
    "price_energy",
    "price_blocks",
    "price_demand",
    "price_reactive",
    "price_export",
    "power_factor",
    "excess_reactive",
    "apply_minimum",
    "component_period",
]


@dataclass(frozen=True, slots=True)
class RatedCharge:
    """One priced line: what was charged, on what quantity, at what rate."""

    code: str
    kind: ChargeKind
    amount: Money
    description: str = ""
    quantity: Quantity | None = None
    rate: Rate | None = None
    period: str | None = None
    quality: Quality = Quality.ACTUAL
    detail: tuple[str, ...] = field(default_factory=tuple)

    @property
    def is_credit(self) -> bool:
        return self.kind is ChargeKind.CREDIT

    @property
    def signed_amount(self) -> Money:
        """Credits reduce a bill, so they carry a negative sign on the total."""

        return -self.amount if self.is_credit else self.amount

    def with_detail(self, *lines: str) -> RatedCharge:
        return RatedCharge(
            code=self.code,
            kind=self.kind,
            amount=self.amount,
            description=self.description,
            quantity=self.quantity,
            rate=self.rate,
            period=self.period,
            quality=self.quality,
            detail=self.detail + tuple(lines),
        )

    def describe(self) -> str:
        parts = [f"{self.code} {self.kind.label}"]
        if self.quantity is not None:
            parts.append(self.quantity.format())
        if self.rate is not None:
            parts.append(f"@ {self.rate.format()}")
        parts.append(f"= {self.amount.format()}")
        return " ".join(parts)


def price_fixed(
    component: FixedCharge,
    days: int,
    factor: ProrationFactor | None = None,
    quality: Quality = Quality.ACTUAL,
) -> RatedCharge:
    """A standing charge, per day or prorated across a partial period."""

    detail: tuple[str, ...]
    if component.is_daily:
        amount = daily_amount(component.rate, days)
        detail = (f"{days} days at {component.rate.format()}",)
    else:
        whole = Money(component.rate.value, component.rate.currency)
        amount = prorate_amount(whole, factor) if factor is not None else whole
        detail = (factor.describe(),) if factor is not None else ()
    return RatedCharge(
        code=component.code,
        kind=ChargeKind.FIXED,
        amount=amount,
        description=component.description,
        quantity=Quantity(Decimal(days), Unit.NONE) if component.is_daily else None,
        rate=component.rate,
        quality=quality,
        detail=detail,
    )


def price_energy(
    component: EnergyCharge,
    quantity: Quantity,
    quality: Quality = Quality.ACTUAL,
) -> RatedCharge:
    """A flat price per unit of energy."""

    if quantity.value < 0:
        raise RatingError(
            "energy charges are priced on a non-negative quantity",
            code=component.code,
            value=str(quantity.value),
        )
    return RatedCharge(
        code=component.code,
        kind=ChargeKind.ENERGY,
        amount=component.rate.apply(quantity),
        description=component.description,
        quantity=quantity,
        rate=component.rate,
        period=component.period,
        quality=quality,
    )


def price_blocks(
    component: BlockEnergyCharge,
    quantity: Quantity,
    days: int = 0,
    quality: Quality = Quality.ACTUAL,
    period_share: Decimal = Decimal(1),
) -> tuple[RatedCharge, ...]:
    """One charge per block that took energy.

    A daily-basis block tariff scales its thresholds by the days billed, so a
    short period does not push a customer into a higher tier for consumption
    they spread over fewer days. A period-basis tariff scales them by
    ``period_share``, the part of the billing period being rated, so the
    allowance of a period split by a rate change is shared between the pieces
    instead of granted to each.
    """

    if component.is_prorated and days <= 0:
        raise RatingError("a daily-basis block charge needs a day count", code=component.code)
    scale = Decimal(days) if component.is_prorated else period_share
    shares = split_into_blocks(quantity.value, component.blocks, scale)
    charges: list[RatedCharge] = []
    for share in shares:
        if share.quantity == 0:
            continue
        charges.append(
            RatedCharge(
                code=f"{component.code}.{share.index + 1}",
                kind=ChargeKind.ENERGY,
                amount=share.rate.apply(share.quantity),
                description=component.description or f"block {share.index + 1}",
                quantity=Quantity(share.quantity, quantity.unit),
                rate=share.rate,
                period=component.period,
                quality=quality,
                detail=(share.describe(),),
            )
        )
    return tuple(charges)


def price_demand(
    component: DemandCharge,
    billing_kw: object,
    measured_kw: object | None = None,
    quality: Quality = Quality.ACTUAL,
) -> RatedCharge:
    """A price per kW of billing demand."""

    billing = to_decimal(billing_kw)
    if billing < 0:
        raise RatingError("billing demand must not be negative", code=component.code)
    detail: list[str] = []
    if measured_kw is not None:
        measured = to_decimal(measured_kw)
        if measured != billing:
            detail.append(f"measured {measured} kW, billed {billing} kW")
    return RatedCharge(
        code=component.code,
        kind=ChargeKind.DEMAND,
        amount=component.rate.apply(billing),
        description=component.description,
        quantity=Quantity(billing, Unit.KW),
        rate=component.rate,
        period=component.period,
        quality=quality,
        detail=tuple(detail),
    )


def power_factor(active_kwh: object, reactive_kvarh: object) -> Decimal:
    """The ratio of active to apparent energy, in ``(0, 1]``."""

    active = to_decimal(active_kwh)
    reactive = to_decimal(reactive_kvarh)
    if active < 0 or reactive < 0:
        raise RatingError("power factor needs non-negative energies")
    if active == 0:
        return Decimal(0) if reactive else Decimal(1)
    apparent = (active * active + reactive * reactive).sqrt()
    return active / apparent


def excess_reactive(active_kwh: object, reactive_kvarh: object, threshold: object) -> Decimal:
    """Reactive energy drawn beyond what the threshold power factor allows.

    At a target power factor ``t`` a customer may draw ``active * tan(acos t)``
    of reactive energy for free; anything beyond that is chargeable.
    """

    active = to_decimal(active_kwh)
    reactive = to_decimal(reactive_kvarh)
    target = to_decimal(threshold)
    if not 0 < target <= 1:
        raise RatingError("power factor threshold must be in (0, 1]", value=str(target))
    allowance = active * (Decimal(1) - target * target).sqrt() / target
    excess = reactive - allowance
    return excess if excess > 0 else Decimal(0)


def price_reactive(
    component: ReactiveCharge,
    active: Quantity,
    reactive: Quantity,
    quality: Quality = Quality.ACTUAL,
) -> RatedCharge | None:
    """A charge for the reactive energy above the tariff's threshold."""

    excess = excess_reactive(active.value, reactive.value, component.power_factor_threshold)
    if excess <= 0:
        return None
    achieved = power_factor(active.value, reactive.value)
    return RatedCharge(
        code=component.code,
        kind=ChargeKind.REACTIVE,
        amount=component.rate.apply(excess),
        description=component.description,
        quantity=Quantity(excess, Unit.KVARH),
        rate=component.rate,
        quality=quality,
        detail=(
            f"power factor {achieved.quantize(Decimal('0.001'))} against "
            f"threshold {component.power_factor_threshold}",
        ),
    )


def price_export(
    component: ExportCredit,
    quantity: Quantity,
    quality: Quality = Quality.ACTUAL,
) -> RatedCharge:
    """A credit for exported energy, stated as a positive amount."""

    if quantity.value < 0:
        raise RatingError("exported energy must not be negative", code=component.code)
    return RatedCharge(
        code=component.code,
        kind=ChargeKind.CREDIT,
        amount=component.rate.apply(quantity),
        description=component.description,
        quantity=quantity,
        rate=component.rate,
        period=component.period,
        quality=quality,
    )


def apply_minimum(
    component: MinimumCharge,
    charges: Sequence[RatedCharge],
    currency: str = "USD",
) -> RatedCharge | None:
    """A top-up line when the bill falls below the tariff's floor."""

    subtotal = Money.zero(currency)
    for charge in charges:
        subtotal = subtotal + charge.signed_amount
    shortfall = component.amount - subtotal
    if shortfall.amount <= 0:
        return None
    return RatedCharge(
        code=component.code,
        kind=ChargeKind.MINIMUM,
        amount=shortfall,
        description=component.description or "minimum charge",
        detail=(f"charges of {subtotal.format()} raised to {component.amount.format()}",),
    )


def component_period(component: RateComponent, default: str | None = None) -> str | None:
    """The period a component bills in, falling back to ``default``."""

    return component.period if component.period is not None else default
