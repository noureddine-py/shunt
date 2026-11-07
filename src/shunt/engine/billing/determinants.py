"""Building rating determinants from measured data.

This is the join between the two halves of the engine.  Below it, everything
is meter data: series, spans, qualities.  Above it, everything is money.  The
functions here take the measurements for one site over one period and reduce
them to the small set of numbers a tariff is priced on.

Interval data and register data reduce differently.  Interval data knows *when*
energy was used, so it splits across time-of-use periods.  Register data does
not, so it produces a single flat total — and a tariff with time-of-use
components rated against register data is an error, not an estimate.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from shunt.core.errors import RatingError
from shunt.core.timeutil import TimeZoneSpec
from shunt.core.units import Quantity, Unit
from shunt.domain.calendar import FLAT_PERIOD, TouCalendar
from shunt.domain.quality import Quality, worst
from shunt.engine.derive.consumption import ConsumptionSpan, consumption_between
from shunt.engine.derive.demand import DemandResult, demand_by_period, measured_demand
from shunt.engine.series.aggregate import totals_by_period
from shunt.engine.series.frame import IntervalSeries
from shunt.engine.tariff.engine import Determinants
from shunt.engine.tariff.schedule import RateSpan

from .period import BillingPeriod

__all__ = [
    "SiteMeasurements",
    "determinants_from_series",
    "determinants_from_spans",
    "determinants_by_rate_span",
    "demand_window",
]


@dataclass(frozen=True, slots=True)
class SiteMeasurements:
    """Everything measured at one site over one period."""

    import_energy: IntervalSeries | None = None
    export_energy: IntervalSeries | None = None
    reactive: IntervalSeries | None = None
    spans: tuple[ConsumptionSpan, ...] = field(default_factory=tuple)
    demand_window_minutes: int = 30

    @property
    def has_interval_data(self) -> bool:
        return self.import_energy is not None and not self.import_energy.is_empty

    @property
    def has_register_data(self) -> bool:
        return bool(self.spans)

    @property
    def quality(self) -> Quality:
        marks = [series.worst_quality() for series in (self.import_energy, self.export_energy, self.reactive) if series]
        marks.extend(span.quality for span in self.spans)
        return worst(marks)

    def sliced(self, start: datetime, end: datetime) -> SiteMeasurements:
        """The same measurements restricted to ``[start, end)``."""

        return SiteMeasurements(
            import_energy=self.import_energy.slice_between(start, end) if self.import_energy else None,
            export_energy=self.export_energy.slice_between(start, end) if self.export_energy else None,
            reactive=self.reactive.slice_between(start, end) if self.reactive else None,
            spans=self.spans,
            demand_window_minutes=self.demand_window_minutes,
        )

    def describe(self) -> str:
        parts = []
        if self.import_energy is not None:
            parts.append(f"import {self.import_energy.billable_total().format()}")
        if self.export_energy is not None:
            parts.append(f"export {self.export_energy.billable_total().format()}")
        if self.spans:
            parts.append(f"{len(self.spans)} register spans")
        return ", ".join(parts) or "no measurements"


def demand_window(series: IntervalSeries, requested: int) -> int:
    """The demand window rounded up to a whole number of intervals.

    A thirty-minute demand window against hourly data is not an error — it is
    a tariff written for finer data than this meter records — so the window
    widens to the resolution rather than the rating failing.
    """

    resolution = series.resolution_minutes
    if requested <= resolution:
        return resolution
    remainder = requested % resolution
    return requested if not remainder else requested + resolution - remainder


def determinants_from_series(
    measurements: SiteMeasurements,
    calendar: TouCalendar,
    zone: TimeZoneSpec,
    days: int,
    include_demand: bool = True,
) -> Determinants:
    """Reduce interval measurements to determinants."""

    if measurements.import_energy is None:
        raise RatingError("no interval data to build determinants from")

    energy_totals = totals_by_period(measurements.import_energy, calendar, zone)
    energy = tuple((total.label, total.quantity) for total in energy_totals)

    if measurements.export_energy is not None and not measurements.export_energy.is_empty:
        export_totals = totals_by_period(measurements.export_energy, calendar, zone)
        export = tuple((total.label, total.quantity) for total in export_totals)
    else:
        export = ()

    demand: tuple[tuple[str, DemandResult], ...] = ()
    overall: DemandResult | None = None
    if include_demand:
        window = demand_window(measurements.import_energy, measurements.demand_window_minutes)
        by_period = demand_by_period(measurements.import_energy, calendar, zone, window)
        demand = tuple(by_period.items())
        overall = measured_demand(measurements.import_energy, window)

    reactive: Quantity | None = None
    if measurements.reactive is not None and not measurements.reactive.is_empty:
        reactive = measurements.reactive.billable_total().to(Unit.KVARH)

    return Determinants(
        days=days,
        energy=energy,
        export=export,
        demand=demand,
        overall_demand=overall,
        reactive=reactive,
        quality=measurements.quality,
    )


def determinants_from_spans(
    spans: Sequence[ConsumptionSpan],
    start: date,
    end: date,
    period_name: str = FLAT_PERIOD,
) -> Determinants:
    """Reduce register spans to a single flat determinant."""

    quantity, quality = consumption_between(spans, start, end)
    days = (end - start).days
    return Determinants(
        days=days,
        energy=((period_name, quantity),),
        quality=quality,
    )


def determinants_by_rate_span(
    measurements: SiteMeasurements,
    rate_spans: Sequence[RateSpan],
    calendar: TouCalendar,
    zone: TimeZoneSpec,
    include_demand: bool = True,
) -> tuple[Determinants, ...]:
    """One set of determinants per tariff-version span.

    Interval data is sliced at the local day boundary each span starts on, so
    a rate change on the 1st takes effect at local midnight rather than at
    whatever hour the UTC series happens to start.
    """

    if not rate_spans:
        raise RatingError("no rate spans to build determinants for")
    results: list[Determinants] = []
    for span in rate_spans:
        if measurements.has_interval_data:
            window = measurements.sliced(zone.day_start(span.start_on), zone.day_start(span.end_on))
            results.append(determinants_from_series(window, calendar, zone, span.days, include_demand))
        elif measurements.has_register_data:
            results.append(determinants_from_spans(measurements.spans, span.start_on, span.end_on))
        else:
            results.append(Determinants(days=span.days, energy=((FLAT_PERIOD, Quantity.zero()),), quality=Quality.MISSING))
    return tuple(results)


def period_days(period: BillingPeriod, spans: Sequence[RateSpan]) -> int:
    """The days actually covered by the spans, which may be fewer than the period."""

    covered = sum(span.days for span in spans)
    if covered > period.days:
        raise RatingError(
            "rate spans cover more days than the billing period",
            period=period.label,
            covered=covered,
        )
    return covered


def flat_determinants(days: int, energy: Quantity, quality: Quality = Quality.ACTUAL) -> Determinants:
    """Determinants for a tariff with no time-of-use structure."""

    return Determinants(days=days, energy=((FLAT_PERIOD, energy),), quality=quality)


def total_energy(determinants: Sequence[Determinants]) -> Decimal:
    """The energy across several spans, for reporting a whole period."""

    return sum((item.total_energy().value for item in determinants), Decimal(0))
