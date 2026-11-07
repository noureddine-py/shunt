"""Billing demand.

Three numbers get confused with each other and are kept apart here:

``measured demand``
    the highest rolling average power the meter saw in the period;
``contract demand``
    the capacity the customer agreed to pay for whether they used it or not;
``billing demand``
    what the tariff actually charges for, which is the measured demand lifted
    by any ratchet and floored by any minimum.

A ratchet remembers past peaks: it sets billing demand to at least a
percentage of the highest demand seen in a trailing window of months.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from shunt.core.errors import RatingError
from shunt.core.timeutil import TimeZoneSpec
from shunt.core.units import Quantity, Unit, to_decimal
from shunt.domain.calendar import TouCalendar
from shunt.domain.quality import Quality
from shunt.engine.series.aggregate import peak_demand, rolling_demand
from shunt.engine.series.frame import IntervalSeries

__all__ = [
    "DemandResult",
    "measured_demand",
    "demand_by_period",
    "apply_ratchet",
    "billing_demand",
    "peak_history",
]


@dataclass(frozen=True, slots=True)
class DemandResult:
    """A demand figure and the reasoning that produced it."""

    measured_kw: Decimal
    billing_kw: Decimal
    at: datetime | None = None
    period: str | None = None
    quality: Quality = Quality.ACTUAL
    ratchet_kw: Decimal | None = None
    minimum_kw: Decimal | None = None
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def is_ratcheted(self) -> bool:
        return self.ratchet_kw is not None and self.ratchet_kw >= self.billing_kw > self.measured_kw

    @property
    def uplift_kw(self) -> Decimal:
        return self.billing_kw - self.measured_kw

    def as_quantity(self) -> Quantity:
        return Quantity(self.billing_kw, Unit.KW)

    def describe(self) -> str:
        label = self.period or "all"
        return f"{label}: measured {self.measured_kw} kW, billed {self.billing_kw} kW"


def measured_demand(series: IntervalSeries, window_minutes: int = 30) -> DemandResult:
    """The highest rolling demand in a series."""

    peak = peak_demand(series, window_minutes)
    return DemandResult(
        measured_kw=peak.value,
        billing_kw=peak.value,
        at=peak.start,
        quality=peak.quality if peak.found else Quality.MISSING,
    )


def demand_by_period(
    series: IntervalSeries,
    calendar: TouCalendar,
    zone: TimeZoneSpec,
    window_minutes: int = 30,
) -> dict[str, DemandResult]:
    """The highest rolling demand inside each time-of-use period.

    The window is evaluated over the whole series and then attributed to the
    period the window *ends* in, so a peak that builds across a period boundary
    is charged to the period that was in force when it was reached.
    """

    demand = rolling_demand(series, window_minutes)
    best: dict[str, DemandResult] = {}
    for interval in demand.intervals():
        if not interval.quality.billable:
            continue
        wall = zone.to_wall(interval.start)
        period = calendar.period_at(wall)
        current = best.get(period)
        if current is None or interval.value > current.measured_kw:
            best[period] = DemandResult(
                measured_kw=interval.value,
                billing_kw=interval.value,
                at=interval.start,
                period=period,
                quality=interval.quality,
            )
    return best


def apply_ratchet(
    current_kw: Decimal | float | str,
    history_kw: Sequence[Decimal | float | str],
    ratchet_percent: Decimal | float | str,
) -> Decimal:
    """The demand floor implied by past peaks."""

    percent = to_decimal(ratchet_percent)
    if percent < 0 or percent > 100:
        raise RatingError("ratchet percent must be a percentage", value=str(percent))
    if not history_kw:
        return to_decimal(current_kw)
    historic_peak = max(to_decimal(value) for value in history_kw)
    floor = historic_peak * percent / Decimal(100)
    current = to_decimal(current_kw)
    return current if current >= floor else floor


def billing_demand(
    result: DemandResult,
    history_kw: Sequence[Decimal | float | str] = (),
    ratchet_percent: Decimal | float | str | None = None,
    minimum_kw: Decimal | float | str | None = None,
    contract_kw: Decimal | float | str | None = None,
) -> DemandResult:
    """Lift a measured demand to what the tariff will actually bill.

    The order matters and is fixed: the ratchet floor first, then the tariff
    minimum, then the contracted capacity.  Each one can only raise the figure.
    """

    billing = result.measured_kw
    notes: list[str] = list(result.notes)
    ratchet_floor: Decimal | None = None

    if ratchet_percent is not None and history_kw:
        ratchet_floor = apply_ratchet(billing, history_kw, ratchet_percent)
        if ratchet_floor > billing:
            notes.append(f"ratchet lifted demand from {billing} to {ratchet_floor} kW")
            billing = ratchet_floor

    minimum = to_decimal(minimum_kw) if minimum_kw is not None else None
    if minimum is not None and minimum > billing:
        notes.append(f"tariff minimum lifted demand from {billing} to {minimum} kW")
        billing = minimum

    contract = to_decimal(contract_kw) if contract_kw is not None else None
    if contract is not None and contract > billing:
        notes.append(f"contract capacity lifted demand from {billing} to {contract} kW")
        billing = contract

    return DemandResult(
        measured_kw=result.measured_kw,
        billing_kw=billing,
        at=result.at,
        period=result.period,
        quality=result.quality,
        ratchet_kw=ratchet_floor,
        minimum_kw=minimum,
        notes=tuple(notes),
    )


def peak_history(monthly_peaks: Mapping[date, Decimal], months: int = 11) -> tuple[Decimal, ...]:
    """The most recent ``months`` peaks, most recent first."""

    if months <= 0:
        raise RatingError("ratchet history must span at least one month", months=months)
    ordered = sorted(monthly_peaks.items(), key=lambda item: item[0], reverse=True)
    return tuple(value for _, value in ordered[:months])
