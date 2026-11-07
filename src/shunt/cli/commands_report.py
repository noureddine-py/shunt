"""Commands that analyse and settle rather than bill."""

from __future__ import annotations

from argparse import Namespace

from shunt.core.errors import CliError
from shunt.core.identity import normalise_id
from shunt.core.units import Quantity
from shunt.engine.analysis.anomaly import find_anomalies
from shunt.engine.analysis.benchmark import metrics_for, rank_sites
from shunt.engine.analysis.loadshape import average_shape
from shunt.report.jsondoc import render_json, statement_document
from shunt.report.settlement import render_statement
from shunt.report.table import Column, Table, key_values
from shunt.services.settlement import settle_feeder

from .context import CliContext, resolve_period

__all__ = ["settle", "shape", "anomalies", "benchmark"]


def settle(context: CliContext, args: Namespace) -> int:
    """Reconcile one feeder against the sites connected to it.

    The work is :func:`shunt.services.settlement.settle_feeder`; this prints
    the statement and exits 1 when it is not publishable.
    """

    start, end = resolve_period(args.from_date, args.to_date, args.month)
    statement = settle_feeder(
        context.feed,
        args.feeder,
        start,
        end,
        Quantity(args.delivered),
        context.settlement_options(args.tolerance),
        reader=context.reader,
    )
    if context.wants_json:
        context.emit(render_json(statement_document(statement)))
    else:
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
