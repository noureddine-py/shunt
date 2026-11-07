"""Comparing sites with each other.

Absolute consumption says almost nothing: a supermarket uses more than a flat
because it is a supermarket.  The comparisons here normalise first — by floor
area, by day, by peak — and then rank, so the outlier that shows up is a site
that is unusual *for its kind*.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

from shunt.core.errors import DataError
from shunt.core.units import Quantity, to_decimal
from shunt.domain.enums import CustomerClass
from shunt.domain.site import Site
from shunt.engine.series.aggregate import load_factor, peak_demand
from shunt.engine.series.frame import IntervalSeries

__all__ = ["SiteMetrics", "BenchmarkResult", "metrics_for", "rank_sites", "percentile"]


@dataclass(frozen=True, slots=True)
class SiteMetrics:
    """The normalised figures a site is compared on."""

    site_id: str
    customer_class: CustomerClass
    consumption: Quantity
    days: int
    peak_kw: Decimal
    load_factor: Decimal
    floor_area_sqm: Decimal | None = None

    @property
    def daily_average(self) -> Decimal:
        if self.days <= 0:
            return Decimal(0)
        return self.consumption.value / Decimal(self.days)

    @property
    def intensity(self) -> Decimal | None:
        """Consumption per square metre, when the floor area is known."""

        if not self.floor_area_sqm:
            return None
        return self.consumption.value / self.floor_area_sqm

    def describe(self) -> str:
        intensity = f", {self.intensity:.2f} kWh/m2" if self.intensity is not None else ""
        return (
            f"{self.site_id}: {self.consumption.format()} over {self.days} days, "
            f"peak {self.peak_kw} kW, load factor {self.load_factor:.2f}{intensity}"
        )


@dataclass(frozen=True, slots=True)
class BenchmarkResult:
    """One site's place among its peers.

    ``percentile`` is ``None`` for a site that is alone in its group: with
    nobody to compare against it is neither high nor low, and reporting it
    at the 100th percentile put every lone site in its class's top decile.
    """

    metrics: SiteMetrics
    rank: int
    of: int
    percentile: Decimal | None
    measure: str

    @property
    def has_peers(self) -> bool:
        return self.percentile is not None

    @property
    def is_top_decile(self) -> bool:
        return self.percentile is not None and self.percentile >= Decimal("90")

    @property
    def is_bottom_decile(self) -> bool:
        return self.percentile is not None and self.percentile <= Decimal("10")

    def describe(self) -> str:
        place = f"{self.percentile:.0f}th" if self.percentile is not None else "no peers"
        return f"{self.metrics.site_id}: {self.measure} rank {self.rank} of {self.of} ({place})"


def metrics_for(
    site: Site,
    series: IntervalSeries,
    days: int,
    demand_window_minutes: int = 30,
) -> SiteMetrics:
    """Reduce one site's series to its comparable figures."""

    if days <= 0:
        raise DataError("benchmark period must cover at least one day", site_id=site.site_id)
    window = max(demand_window_minutes, series.resolution_minutes)
    peak = peak_demand(series, window)
    return SiteMetrics(
        site_id=site.site_id,
        customer_class=site.customer_class,
        consumption=series.billable_total(),
        days=days,
        peak_kw=peak.value,
        load_factor=load_factor(series, window),
        floor_area_sqm=site.floor_area_sqm,
    )


def percentile(values: Sequence[Decimal], value: Decimal) -> Decimal:
    """The share of ``values`` at or below ``value``, as a percentage."""

    if not values:
        raise DataError("cannot take a percentile of an empty set")
    at_or_below = sum(1 for item in values if item <= value)
    return Decimal(at_or_below) * Decimal(100) / Decimal(len(values))


def _measure_of(metrics: SiteMetrics, measure: str) -> Decimal:
    if measure == "consumption":
        return metrics.consumption.value
    if measure == "daily":
        return metrics.daily_average
    if measure == "peak":
        return metrics.peak_kw
    if measure == "load_factor":
        return metrics.load_factor
    if measure == "intensity":
        intensity = metrics.intensity
        if intensity is None:
            raise DataError("site has no floor area to compare intensity on", site_id=metrics.site_id)
        return intensity
    raise DataError("unknown benchmark measure", measure=measure)


def rank_sites(
    metrics: Sequence[SiteMetrics],
    measure: str = "daily",
    within_class: bool = True,
) -> tuple[BenchmarkResult, ...]:
    """Rank sites on one measure, highest first.

    Ranking inside a customer class is the default because comparing a factory
    with a house tells nobody anything.  Sites with equal values share a rank
    (1, 2, 2, 4), so a tie is not broken by the order the sites were listed in.
    """

    if not metrics:
        return ()
    groups: dict[object, list[SiteMetrics]] = {}
    for item in metrics:
        key = item.customer_class if within_class else None
        groups.setdefault(key, []).append(item)

    results: list[BenchmarkResult] = []
    for group in groups.values():
        values = [_measure_of(item, measure) for item in group]
        ordered = sorted(zip(group, values), key=lambda pair: pair[1], reverse=True)
        rank = 0
        for position, (item, value) in enumerate(ordered, start=1):
            if position == 1 or value != ordered[position - 2][1]:
                rank = position
            results.append(
                BenchmarkResult(
                    metrics=item,
                    rank=rank,
                    of=len(group),
                    percentile=percentile(values, value) if len(group) > 1 else None,
                    measure=measure,
                )
            )
    return tuple(sorted(results, key=lambda result: (result.metrics.site_id,)))


def class_averages(metrics: Sequence[SiteMetrics], measure: str = "daily") -> Mapping[CustomerClass, Decimal]:
    """The mean of ``measure`` for each customer class present."""

    sums: dict[CustomerClass, Decimal] = {}
    counts: dict[CustomerClass, int] = {}
    for item in metrics:
        value = _measure_of(item, measure)
        sums[item.customer_class] = sums.get(item.customer_class, Decimal(0)) + value
        counts[item.customer_class] = counts.get(item.customer_class, 0) + 1
    return {
        customer_class: sums[customer_class] / Decimal(counts[customer_class]) for customer_class in sums
    }


def deviation_from_class(metrics: Sequence[SiteMetrics], measure: str = "daily") -> Mapping[str, Decimal]:
    """How far each site sits from its class average, as a ratio."""

    averages = class_averages(metrics, measure)
    result: dict[str, Decimal] = {}
    for item in metrics:
        average = averages.get(item.customer_class, Decimal(0))
        if average == 0:
            result[item.site_id] = Decimal(0)
            continue
        result[item.site_id] = to_decimal(_measure_of(item, measure)) / average
    return result
