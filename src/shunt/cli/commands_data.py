"""Commands that look at the data rather than at the money."""

from __future__ import annotations

from argparse import Namespace

from shunt.core.diagnostics import Severity
from shunt.core.errors import CliError
from shunt.core.identity import ChannelKey, normalise_id
from shunt.ingest.spec import FEED_SPECS, describe_feed
from shunt.report.jsondoc import diagnostics_document, render_json
from shunt.report.quality import render_diagnostics, render_vee
from shunt.report.table import Column, Table, key_values
from shunt.series.quality import summarise

from .context import CliContext, resolve_period

__all__ = ["describe", "validate", "channels", "vee"]


def describe(context: CliContext, args: Namespace) -> int:
    """Summarise what was loaded, and what a feed may contain."""

    reference = context.reference
    if context.wants_json:
        config = context.config
        context.emit(
            render_json(
                {
                    "configuration": {
                        "currency": config.currency,
                        "resolution_minutes": config.resolution_minutes,
                        "rounding": config.rounding,
                        "zone": config.zone.name,
                    },
                    "diagnostics": context.diagnostics.counts(),
                    "feed": {
                        "accounts": len(reference.accounts),
                        "agreements": len(reference.agreements),
                        "calendars": len(reference.calendars),
                        "interval_records": len(context.feed.intervals),
                        "meters": len(reference.meters),
                        "register_reads": len(context.feed.reads),
                        "sites": len(reference.sites),
                        "tariffs": len(reference.tariffs),
                    },
                    "files": [
                        {"columns": list(spec.columns), "file": spec.filename, "mandatory": spec.mandatory}
                        for spec in FEED_SPECS
                    ],
                }
            )
        )
        return 0
    context.emit(
        key_values(
            [
                ("Sites", len(reference.sites)),
                ("Meters", len(reference.meters)),
                ("Accounts", len(reference.accounts)),
                ("Agreements", len(reference.agreements)),
                ("Tariffs", len(reference.tariffs)),
                ("Calendars", len(reference.calendars)),
                ("Register reads", len(context.feed.reads)),
                ("Interval records", len(context.feed.intervals)),
                ("Diagnostics", len(context.diagnostics)),
                ("Configuration", context.config.describe()),
            ]
        )
    )
    if context.verbose:
        context.emit()
        context.emit("feed files")
        context.emit(describe_feed())
    return 0


def validate(context: CliContext, args: Namespace) -> int:
    """Print every diagnostic the load produced; fail if any are errors."""

    minimum = Severity.parse(getattr(args, "severity", "info"))
    if context.wants_json:
        context.emit(render_json(diagnostics_document(context.diagnostics, minimum)))
    else:
        context.emit(render_diagnostics(context.diagnostics, minimum))
    return 1 if context.diagnostics.has_errors else 0


def channels(context: CliContext, args: Namespace) -> int:
    """List interval channels with the share of usable data in the period."""

    start, end = resolve_period(args.from_date, args.to_date, args.month)
    site = getattr(args, "site", None)
    wanted = normalise_id(site, "site id") if site else None
    table = Table(
        (
            Column("channel"),
            Column("site"),
            Column("kind"),
            Column("intervals", "right"),
            Column("coverage", "right"),
            Column("worst"),
        ),
        title=f"channels {start.isoformat()}..{end.isoformat()}",
    )
    for meter in context.reference.meters:
        if wanted and meter.site_id != wanted:
            continue
        for channel in meter.channels:
            if not channel.is_interval:
                table.add(str(channel.key), meter.site_id, channel.kind.label, "-", "-", "register")
                continue
            series = context.channel_series(channel.key, start, end, clean=False)
            report = summarise(series)
            table.add(
                str(channel.key),
                meter.site_id,
                channel.kind.label,
                report.interval_count,
                f"{report.coverage:.1%}",
                report.worst.label,
            )
    if table.is_empty:
        context.emit("no channels matched")
        return 1
    context.emit(table.render())
    return 0


def vee(context: CliContext, args: Namespace) -> int:
    """Run the VEE pipeline over one channel and show what it did."""

    start, end = resolve_period(args.from_date, args.to_date, args.month)
    try:
        key = ChannelKey.parse(args.channel)
    except Exception as exc:  # noqa: BLE001 - re-raised as a CLI error
        raise CliError("channel must be written meter:channel", value=args.channel) from exc

    from shunt.vee.pipeline import run_vee

    raw = context.channel_series(key, start, end, clean=False)
    outcome = run_vee(raw, context.vee_settings(key))
    context.emit(render_vee(outcome, str(key)))
    return 0
