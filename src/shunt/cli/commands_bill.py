"""Commands that produce money."""

from __future__ import annotations

from argparse import Namespace

from shunt.core.errors import BillingError, RatingError
from shunt.engine.billing.period import BillingPeriod
from shunt.engine.tariff.schedule import spans_for_agreement
from shunt.report.invoice import render_invoice, render_invoice_list
from shunt.report.jsondoc import (
    diagnostics_document,
    error_document,
    invoice_document,
    money_document,
    render_json,
)
from shunt.report.quality import render_diagnostics
from shunt.report.table import Column, Table
from shunt.services.billing import bill_agreement, run_billing

from .context import CliContext, resolve_period

__all__ = ["bill", "invoice", "determinants"]


def _period(args: Namespace) -> BillingPeriod:
    start, end = resolve_period(args.from_date, args.to_date, args.month)
    return BillingPeriod(start, end)


def bill(context: CliContext, args: Namespace) -> int:
    """Bill every agreement that covers any day of the period."""

    period = _period(args)
    options = context.billing_options(getattr(args, "demand_window", 30))
    run = run_billing(context.feed, period, options)

    if context.wants_json:
        total = run.total()
        context.emit(
            render_json(
                {
                    "diagnostics": diagnostics_document(run.diagnostics)["diagnostics"],
                    "invoices": [invoice_document(item) for item in run.invoices],
                    "period": {"start_on": period.start_on, "end_on": period.end_on, "days": period.days},
                    "skipped": [
                        {"agreement_id": agreement_id, "reason": reason} for agreement_id, reason in run.skipped
                    ],
                    "total": money_document(total) if total is not None else None,
                }
            )
        )
        return 1 if run.skipped else 0

    if getattr(args, "detail", False):
        for item in run.invoices:
            context.emit(render_invoice(item))
            context.emit()
    context.emit(render_invoice_list(run.invoices, f"billing {period.label}"))

    if run.skipped:
        context.emit()
        table = Table((Column("agreement"), Column("reason")), title="skipped")
        for agreement_id, reason in run.skipped:
            table.add(agreement_id, reason)
        context.emit(table.render())
    if context.verbose and len(run.diagnostics):
        context.emit()
        context.emit(render_diagnostics(run.diagnostics))
    return 1 if run.skipped else 0


def invoice(context: CliContext, args: Namespace) -> int:
    """Bill one agreement and print the invoice in full."""

    period = _period(args)
    agreement = context.require_agreement(args.agreement)
    options = context.billing_options()
    try:
        document = bill_agreement(context.feed, agreement, period, options, log=context.diagnostics)
    except (BillingError, RatingError) as exc:
        if context.wants_json:
            context.emit(render_json({"agreement_id": agreement.agreement_id, "error": error_document(exc)}))
        else:
            context.emit(f"could not bill {agreement.agreement_id}: {exc}")
        return 1
    context.emit(render_json(invoice_document(document)) if context.wants_json else render_invoice(document))
    return 0


def determinants(context: CliContext, args: Namespace) -> int:
    """Show the measured quantities a bill would be rated on."""

    from shunt.engine.billing.determinants import determinants_from_series, determinants_from_spans
    from shunt.services.billing import measurements_for

    period = _period(args)
    agreement = context.require_agreement(args.agreement)
    reference = context.reference
    tariff = reference.tariff_for(agreement)
    spans = spans_for_agreement(agreement, tariff, period.start_on, period.end_on)
    if not spans:
        context.emit(f"{agreement.agreement_id} covers no day of {period.label}")
        return 1

    measurements = measurements_for(context.feed, agreement, period, context.billing_options())
    context.emit(f"{agreement.describe()}")
    context.emit(measurements.describe())
    context.emit()

    table = Table(
        (Column("span"), Column("days", "right"), Column("period"), Column("energy", "right"), Column("quality")),
        title="determinants",
    )
    zone = context.config.zone
    for span in spans:
        calendar = reference.calendars.get(span.version.calendar_code)
        if measurements.has_interval_data:
            window = measurements.sliced(zone.day_start(span.start_on), zone.day_start(span.end_on))
            values = determinants_from_series(window, calendar, zone, span.days)
        else:
            values = determinants_from_spans(measurements.spans, span.start_on, span.end_on)
        for name, quantity in values.energy:
            table.add(span.start_on.isoformat(), span.days, name, quantity.format(1), values.quality.label)
        if values.overall_demand is not None:
            table.add(span.start_on.isoformat(), span.days, "peak demand", f"{values.overall_demand.billing_kw} kW", "")
    context.emit(table.render())
    return 0
