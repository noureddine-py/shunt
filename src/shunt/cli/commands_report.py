"""Commands that analyse and settle rather than bill."""

from __future__ import annotations

from argparse import Namespace
from datetime import date
from decimal import Decimal

from shunt.analysis.anomaly import find_anomalies
from shunt.analysis.benchmark import metrics_for, rank_sites
from shunt.analysis.loadshape import average_shape
from shunt.core.errors import CliError
from shunt.core.identity import normalise_id
from shunt.core.units import Quantity
from shunt.domain.site import Site
from shunt.report.jsondoc import render_json, statement_document
from shunt.report.settlement import render_statement
from shunt.report.table import Column, Table, key_values
from shunt.settlement.statement import build_statement

from .context import CliContext, resolve_period

__all__ = ["settle", "shape", "anomalies", "benchmark"]


def settle(context: CliContext, args: Namespace) -> int:
    """Reconcile one feeder against the sites connected to it.

    A site's energy is taken over the days it was connected.  A site whose
    series still has missing or suspect intervals after VEE, or that has no
    interval data at all, is listed as a data gap: its figure understates
    what it drew, the residual overstates what is unaccounted for, and the
    statement is not publishable until the data is complete.
    """

    start, end = resolve_period(args.from_date, args.to_date, args.month)
    feeder_id = normalise_id(args.feeder, "feeder id")
    sites = [site for site in context.reference.sites if site.feeder_id == feeder_id]
    if not sites:
        raise CliError("no sites are connected to this feeder", feeder_id=feeder_id)

    totals: dict[str, Quantity] = {}
    factors: dict[str, Decimal] = {}
    gaps: list[tuple[str, str]] = []
    for site in sites:
        window = _connected_window(site, start, end)
        if window is None:
            continue
        try:
            series = context.site_series(site.site_id, *window)
        except CliError:
            gaps.append((site.site_id, "no interval data; not accounted for"))
            continue
        totals[site.site_id] = series.billable_total()
        factors[site.site_id] = context.reference.network.loss_factor_for(site.feeder_id or None, site.voltage)
        unusable = sum(1 for quality in series.qualities if not quality.billable)
        if unusable:
            gaps.append((site.site_id, f"{unusable} of {series.count} intervals missing or suspect"))
    if not totals:
        raise CliError("no site behind this feeder has interval data", feeder_id=feeder_id)

    statement = build_statement(
        feeder_id=feeder_id,
        start_on=start,
        end_on=end,
        delivered=Quantity(args.delivered),
        site_totals=totals,
        loss_factors=factors,
        tolerance=args.tolerance,
        data_gaps=gaps,
    )
    if context.wants_json:
        context.emit(render_json(statement_document(statement)))
    else:
        context.emit(render_statement(statement))
    return 0 if statement.is_publishable else 1


def _connected_window(site: Site, start: date, end: date) -> tuple[date, date] | None:
    """The part of ``[start, end)`` the site was connected for, if any."""

    lower = max(start, site.connected_on) if site.connected_on else start
    upper = min(end, site.disconnected_on) if site.disconnected_on else end
    return (lower, upper) if lower < upper else None


def shape(context: CliContext, args: Namespace) -> int:
    """Show the average day of a site."""

    start, end = resolve_period(args.from_date, args.to_date, args.month)
    series = context.site_series(args.site, start, end)
    result = average_shape(series, context.config.zone)
    if not result.day_count:
        context.emit("no whole days of usable data in this period")
        return 1

    context.emit(
        key_values(
            [
                ("Site", normalise_id(args.site, "site id")),
                ("Period", f"{start.isoformat()}..{end.isoformat()}"),
                ("Whole days", result.day_count),
                ("Peak", f"{result.peak_value} at {result.peak_time}"),
                ("Base load", str(result.base_load)),
                ("Load factor", f"{result.load_factor():.3f}"),
            ]
        )
    )
    context.emit()
    table = Table((Column("time"), Column("mean", "right"), Column("share", "right")), title="average day")
    shares = result.normalised()
    for slot, value in enumerate(result.slots):
        minute = slot * result.resolution_minutes
        table.add(f"{minute // 60:02d}:{minute % 60:02d}", f"{value:.3f}", f"{shares[slot]:.4f}")
    context.emit(table.render())
    return 0


def anomalies(context: CliContext, args: Namespace) -> int:
    """Flag the days of a site that do not look like the others."""

    start, end = resolve_period(args.from_date, args.to_date, args.month)
    series = context.site_series(args.site, start, end)
    report = find_anomalies(series, context.config.zone, args.threshold)
    context.emit(report.describe())
    if not report.was_judged:
        return 1
    if report.is_clean:
        return 0
    context.emit()
    table = Table(
        (Column("day"), Column("value", "right"), Column("score", "right"), Column("direction")),
        title="flagged days",
    )
    for item in report.anomalies:
        table.add(item.day.isoformat(), f"{item.value:.3f}", f"{item.score:.2f}", item.direction)
    context.emit(table.render())
    return 0


def benchmark(context: CliContext, args: Namespace) -> int:
    """Rank every site with usable interval data against others of its class.

    A site whose series has no billable interval in the period is left out:
    ranking it would only rank a gap, and its zeros tie with every other
    empty site at the top of the table.
    """

    start, end = resolve_period(args.from_date, args.to_date, args.month)
    days = (end - start).days
    collected = []
    for site in context.reference.sites:
        try:
            series = context.site_series(site.site_id, start, end)
        except CliError:
            continue
        if not any(quality.billable for quality in series.qualities):
            continue
        collected.append(metrics_for(site, series, days))
    if not collected:
        context.emit("no site has usable interval data in this period")
        return 1

    results = rank_sites(collected, getattr(args, "measure", "daily"))
    table = Table(
        (
            Column("site"),
            Column("class"),
            Column("consumption", "right"),
            Column("peak kW", "right"),
            Column("load factor", "right"),
            Column("rank", "right"),
            Column("percentile", "right"),
        ),
        title=f"benchmark by {getattr(args, 'measure', 'daily')}",
    )
    for result in results:
        item = result.metrics
        table.add(
            item.site_id,
            item.customer_class.label,
            item.consumption.format(1),
            f"{item.peak_kw:.2f}",
            f"{item.load_factor:.3f}",
            f"{result.rank}/{result.of}",
            f"{result.percentile:.0f}" if result.percentile is not None else "-",
        )
    context.emit(table.render())
    return 0
