"""Commands that analyse and settle rather than bill."""

from __future__ import annotations

from argparse import Namespace
from decimal import Decimal

from ..analysis.anomaly import find_anomalies
from ..analysis.benchmark import metrics_for, rank_sites
from ..analysis.loadshape import average_shape
from ..core.identity import normalise_id
from ..errors import CliError
from ..report.settlement import render_statement
from ..report.table import Column, Table, key_values
from ..settlement.statement import build_statement
from ..units import Quantity
from .context import CliContext, resolve_period

__all__ = ["settle", "shape", "anomalies", "benchmark"]


def settle(context: CliContext, args: Namespace) -> int:
    """Reconcile one feeder against the sites connected to it."""

    start, end = resolve_period(args.from_date, args.to_date, args.month)
    feeder_id = normalise_id(args.feeder, "feeder id")
    sites = [site for site in context.reference.sites if site.feeder_id == feeder_id]
    if not sites:
        raise CliError("no sites are connected to this feeder", feeder_id=feeder_id)

    totals: dict[str, Quantity] = {}
    factors: dict[str, Decimal] = {}
    for site in sites:
        try:
            series = context.site_series(site.site_id, start, end)
        except CliError:
            continue
        totals[site.site_id] = series.billable_total()
        factors[site.site_id] = context.reference.network.loss_factor_for(site.feeder_id or None, site.voltage)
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
    )
    context.emit(render_statement(statement))
    return 0 if statement.is_publishable else 1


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
    """Rank every site with interval data against others of its class."""

    start, end = resolve_period(args.from_date, args.to_date, args.month)
    days = (end - start).days
    collected = []
    for site in context.reference.sites:
        try:
            series = context.site_series(site.site_id, start, end)
        except CliError:
            continue
        collected.append(metrics_for(site, series, days))
    if not collected:
        raise CliError("no site has interval data in this period")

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
            f"{result.percentile:.0f}",
        )
    context.emit(table.render())
    return 0
