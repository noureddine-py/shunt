"""Settling a feeder: reconcile what it delivered against the sites behind it.

This is the use case the ``settle`` command runs, available to a program
without going through the command line: measure every site connected to the
feeder over the days it was connected, gross each up for losses at its
voltage, and build the statement.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from shunt.core.config import DEFAULT_CONFIG, EngineConfig
from shunt.core.errors import SettlementError
from shunt.core.identity import normalise_id
from shunt.core.units import Quantity
from shunt.domain.feed import Feed
from shunt.domain.site import Site
from shunt.engine.settlement.statement import SettlementStatement, build_statement
from shunt.engine.vee.pipeline import VeeSettings

from .metering import MeterReader

__all__ = ["SettlementOptions", "connected_window", "settle_feeder"]


@dataclass(frozen=True, slots=True)
class SettlementOptions:
    """Everything a settlement needs beyond the data and the feeder."""

    config: EngineConfig = DEFAULT_CONFIG
    vee: VeeSettings = field(default_factory=VeeSettings)
    #: The residual share, of what was delivered, that still reconciles.
    tolerance: object = "0.005"


def settle_feeder(
    feed: Feed,
    feeder_id: str,
    start_on: date,
    end_on: date,
    delivered: Quantity,
    options: SettlementOptions | None = None,
    reader: MeterReader | None = None,
) -> SettlementStatement:
    """Reconcile one feeder over ``[start_on, end_on)`` against its sites.

    A site's energy is taken over the days it was connected.  A site whose
    series still has missing or suspect intervals after VEE, or that has no
    interval data at all, is listed as a data gap: its figure understates
    what it drew, the residual overstates what is unaccounted for, and the
    statement is not publishable until the data is complete.

    ``reader`` lets a caller that has already grouped the feed's records
    share them; by default one is built from ``options``.
    """

    settings = options or SettlementOptions()
    meter = reader or MeterReader(feed, settings.config.zone, settings.vee)
    wanted = normalise_id(feeder_id, "feeder id")
    sites = [site for site in feed.reference.sites if site.feeder_id == wanted]
    if not sites:
        raise SettlementError("no sites are connected to this feeder", feeder_id=wanted)

    totals: dict[str, Quantity] = {}
    factors: dict[str, Decimal] = {}
    gaps: list[tuple[str, str]] = []
    for site in sites:
        window = connected_window(site, start_on, end_on)
        if window is None:
            continue
        series = meter.site_imports(site.site_id, *window)
        if series is None:
            gaps.append((site.site_id, "no interval data; not accounted for"))
            continue
        totals[site.site_id] = series.billable_total()
        factors[site.site_id] = feed.reference.network.loss_factor_for(site.feeder_id or None, site.voltage)
        unusable = sum(1 for quality in series.qualities if not quality.billable)
        if unusable:
            gaps.append((site.site_id, f"{unusable} of {series.count} intervals missing or suspect"))
    if not totals:
        raise SettlementError("no site behind this feeder has interval data", feeder_id=wanted)

    return build_statement(
        feeder_id=wanted,
        start_on=start_on,
        end_on=end_on,
        delivered=delivered,
        site_totals=totals,
        loss_factors=factors,
        tolerance=settings.tolerance,
        data_gaps=gaps,
    )


def connected_window(site: Site, start: date, end: date) -> tuple[date, date] | None:
    """The part of ``[start, end)`` the site was connected for, if any."""

    lower = max(start, site.connected_on) if site.connected_on else start
    upper = min(end, site.disconnected_on) if site.disconnected_on else end
    return (lower, upper) if lower < upper else None
