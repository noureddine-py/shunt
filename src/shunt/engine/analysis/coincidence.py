"""Coincidence: how much of a site's peak lands on the system's peak.

Network charges are usually recovered on the system peak, not on each site's
own peak, because the network has to be built for the moment everything runs
at once.  The coincidence factor — a site's demand at the system peak divided
by its own peak — is what turns individual peaks into a fair share of that
cost.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from shunt.core.errors import SeriesError
from shunt.core.identity import normalise_id
from shunt.engine.series.aggregate import PeakResult, peak_demand, rolling_demand
from shunt.engine.series.frame import IntervalSeries
from shunt.engine.series.ops import sum_series

__all__ = ["CoincidenceEntry", "CoincidenceReport", "system_peak", "coincidence_report"]


@dataclass(frozen=True, slots=True)
class CoincidenceEntry:
    """One site's demand at the system peak, against its own."""

    site_id: str
    own_peak_kw: Decimal
    at_system_peak_kw: Decimal

    @property
    def factor(self) -> Decimal:
        if self.own_peak_kw == 0:
            return Decimal(0)
        return self.at_system_peak_kw / self.own_peak_kw

    @property
    def is_coincident(self) -> bool:
        """Whether the site was at four fifths of its own peak or more."""

        return self.factor >= Decimal("0.8")

    def describe(self) -> str:
        return (
            f"{self.site_id}: own {self.own_peak_kw} kW, "
            f"{self.at_system_peak_kw} kW at system peak (factor {self.factor:.2f})"
        )


@dataclass(frozen=True, slots=True)
class CoincidenceReport:
    """The system peak and every site's contribution to it."""

    peak: PeakResult
    entries: tuple[CoincidenceEntry, ...]
    window_minutes: int

    @property
    def peak_at(self) -> datetime | None:
        return self.peak.start

    @property
    def system_peak_kw(self) -> Decimal:
        return self.peak.value

    @property
    def diversity_factor(self) -> Decimal:
        """Sum of individual peaks divided by the system peak."""

        if self.system_peak_kw == 0:
            return Decimal(0)
        total = sum((entry.own_peak_kw for entry in self.entries), Decimal(0))
        return total / self.system_peak_kw

    def entry_for(self, site_id: str) -> CoincidenceEntry | None:
        wanted = normalise_id(site_id, "site id")
        for entry in self.entries:
            if entry.site_id == wanted:
                return entry
        return None

    def describe(self) -> str:
        when = self.peak_at.isoformat() if self.peak_at else "never"
        return (
            f"system peak {self.system_peak_kw} kW at {when} across {len(self.entries)} sites "
            f"(diversity {self.diversity_factor:.2f})"
        )


def system_peak(series_by_site: Mapping[str, IntervalSeries], window_minutes: int = 30) -> PeakResult:
    """The peak of the summed load of every site."""

    if not series_by_site:
        raise SeriesError("no series to take a system peak from")
    combined = sum_series(series_by_site.values())
    return peak_demand(combined, max(window_minutes, combined.resolution_minutes))


def coincidence_report(
    series_by_site: Mapping[str, IntervalSeries],
    window_minutes: int = 30,
) -> CoincidenceReport:
    """The system peak and each site's demand at that moment."""

    peak = system_peak(series_by_site, window_minutes)
    entries: list[CoincidenceEntry] = []
    for site_id, series in series_by_site.items():
        window = max(window_minutes, series.resolution_minutes)
        own = peak_demand(series, window)
        at_peak = Decimal(0)
        if peak.start is not None:
            demand = rolling_demand(series, window)
            if demand.covers(peak.start):
                at_peak = demand.value_at(peak.start)
        entries.append(CoincidenceEntry(normalise_id(site_id, "site id"), own.value, at_peak))
    return CoincidenceReport(peak, tuple(entries), window_minutes)
