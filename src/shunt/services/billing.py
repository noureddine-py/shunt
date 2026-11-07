"""Running a billing cycle.

Take a feed, a billing period and a set of options, and produce invoices.
This is the use case that owns the order of operations — measure, validate,
estimate, reduce to determinants, rate, tax, number.  The engine packages it
calls each do one of those steps and know nothing about the others.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date

from shunt.core.config import DEFAULT_CONFIG, EngineConfig
from shunt.core.diagnostics import DiagnosticLog
from shunt.core.errors import BillingError, RatingError
from shunt.domain.agreement import Agreement
from shunt.domain.enums import ChannelKind, Direction
from shunt.domain.feed import Feed
from shunt.domain.reference import ReferenceData
from shunt.engine.billing.determinants import (
    SiteMeasurements,
    determinants_from_series,
    determinants_from_spans,
)
from shunt.engine.billing.invoice import Invoice, InvoiceBuilder, combined_total
from shunt.engine.billing.period import BillingPeriod
from shunt.engine.billing.taxes import TaxTable
from shunt.engine.derive.consumption import ConsumptionSpan, spans_from_reads
from shunt.engine.series.frame import IntervalSeries
from shunt.engine.series.ops import sum_series
from shunt.engine.series.quality import summarise
from shunt.engine.tariff.engine import RatingContext, rate_period
from shunt.engine.tariff.proration import ProrationBasis
from shunt.engine.tariff.schedule import spans_for_agreement
from shunt.engine.vee.pipeline import VeeSettings

from .metering import MeterReader

__all__ = ["BillingOptions", "BillingRun", "measurements_for", "bill_agreement", "run_billing"]


@dataclass(frozen=True, slots=True)
class BillingOptions:
    """Everything a run needs beyond the data itself."""

    config: EngineConfig = DEFAULT_CONFIG
    taxes: TaxTable = field(default_factory=TaxTable)
    vee: VeeSettings = field(default_factory=VeeSettings)
    demand_window_minutes: int = 30
    include_demand: bool = True
    issue_on: date | None = None
    due_days: int = 21
    #: Bill anyway when data is incomplete, marking the invoice estimated.
    allow_incomplete: bool = True
    #: How a per-period fixed charge is prorated when an agreement covers only
    #: part of a billing period. A fully covered period is always billed once.
    proration_basis: ProrationBasis = ProrationBasis.NOMINAL_DAYS

    @property
    def zone(self):
        return self.config.zone

    @property
    def currency(self) -> str:
        return self.config.currency


@dataclass(slots=True)
class BillingRun:
    """The invoices a run produced, and what it could not bill."""

    invoices: list[Invoice] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)
    diagnostics: DiagnosticLog = field(default_factory=DiagnosticLog)

    @property
    def count(self) -> int:
        return len(self.invoices)

    def total(self):
        if not self.invoices:
            return None
        return combined_total(self.invoices, self.invoices[0].currency)

    def describe(self) -> str:
        parts = [f"{self.count} invoices"]
        if self.skipped:
            parts.append(f"{len(self.skipped)} skipped")
        total = self.total()
        if total is not None:
            parts.append(total.format())
        return ", ".join(parts)


def _channels_for(reference: ReferenceData, agreement: Agreement, period: BillingPeriod):
    """The channels that were live at the site for any day of the period."""

    meters = (
        [reference.meters.require(meter_id) for meter_id in agreement.meter_ids]
        if agreement.meter_ids
        else list(reference.meters_for_site(agreement.site_id))
    )
    live = [
        meter
        for meter in meters
        if meter.bills
        and (meter.is_installed_on(period.start_on) or meter.is_installed_on(period.last_day))
    ]
    return [channel for meter in live for channel in meter.channels]


def measurements_for(
    feed: Feed,
    agreement: Agreement,
    period: BillingPeriod,
    options: BillingOptions | None = None,
    log: DiagnosticLog | None = None,
) -> SiteMeasurements:
    """Assemble and clean every measurement behind one agreement's bill."""

    settings = options or BillingOptions()
    zone = settings.zone
    start = zone.day_start(period.start_on)
    end = zone.day_start(period.end_on)
    reader = MeterReader(feed, zone, settings.vee)
    channels = _channels_for(feed.reference, agreement, period)
    if not channels:
        raise BillingError(
            "no channels are attached to this site for the period",
            site_id=agreement.site_id,
            period=period.label,
        )

    read_groups = feed.reads_by_channel()

    imports: list[IntervalSeries] = []
    exports: list[IntervalSeries] = []
    reactives: list[IntervalSeries] = []
    spans: list[ConsumptionSpan] = []

    for channel in channels:
        if channel.is_interval and channel.key in reader.records:
            cleaned = reader.clean_between(channel, start, end, log=log)
            if channel.kind is ChannelKind.REACTIVE:
                reactives.append(cleaned)
            elif channel.direction is Direction.EXPORT:
                exports.append(cleaned)
            else:
                imports.append(cleaned)
            continue
        reads = read_groups.get(channel.key, ())
        if len(reads) >= 2:
            spans.extend(spans_from_reads(reads, channel))
        elif log is not None:
            log.warning(
                "billing.no_data",
                "channel produced neither interval data nor a pair of reads",
                channel=str(channel.key),
                period=period.label,
            )

    if log is not None:
        for series in imports + exports + reactives:
            if not series.is_complete():
                report = summarise(series)
                log.warning(
                    "billing.incomplete_data",
                    "intervals could not be used and were left out of the total",
                    channel=str(series.key) if series.key else None,
                    intervals=report.missing_intervals,
                    coverage=round(report.coverage, 4),
                )

    return SiteMeasurements(
        import_energy=sum_series(imports) if imports else None,
        export_energy=sum_series(exports) if exports else None,
        reactive=sum_series(reactives) if reactives else None,
        spans=tuple(spans),
        demand_window_minutes=settings.demand_window_minutes,
    )


def bill_agreement(
    feed: Feed,
    agreement: Agreement,
    period: BillingPeriod,
    options: BillingOptions | None = None,
    sequence: int = 1,
    log: DiagnosticLog | None = None,
) -> Invoice:
    """Produce one invoice for one agreement over one period."""

    settings = options or BillingOptions()
    reference = feed.reference
    account = reference.accounts.require(agreement.account_id)
    tariff = reference.tariff_for(agreement)
    spans = spans_for_agreement(agreement, tariff, period.start_on, period.end_on)
    if not spans:
        raise BillingError(
            "the agreement covers no day of this period",
            agreement_id=agreement.agreement_id,
            period=period.label,
        )

    measurements = measurements_for(feed, agreement, period, settings, log)
    zone = settings.zone

    determinants = []
    for span in spans:
        calendar = reference.calendars.get(span.version.calendar_code)
        if measurements.has_interval_data:
            window = measurements.sliced(zone.day_start(span.start_on), zone.day_start(span.end_on))
            determinants.append(
                determinants_from_series(window, calendar, zone, span.days, settings.include_demand)
            )
        elif measurements.has_register_data:
            if span.version.needs_calendar:
                raise RatingError(
                    "a time-of-use tariff cannot be rated from register reads",
                    tariff_code=tariff.code,
                    agreement_id=agreement.agreement_id,
                )
            determinants.append(determinants_from_spans(measurements.spans, span.start_on, span.end_on))
        elif settings.allow_incomplete:
            determinants.append(
                determinants_from_spans((), span.start_on, span.end_on)
            )
        else:
            raise BillingError(
                "no measurements for this agreement",
                agreement_id=agreement.agreement_id,
                period=period.label,
            )

    context = RatingContext(
        currency=account.currency,
        zone=zone,
        nominal_days=account.cycle.nominal_days(),
        contract_demand_kw=agreement.contracted_demand_kw,
        ratchet_percent=agreement.ratchet_percent,
        proration_basis=settings.proration_basis,
        period_days=period.days,
        period_start=period.start_on,
    )
    rated = rate_period(spans, determinants, context)

    builder = InvoiceBuilder(
        account,
        period,
        currency=account.currency,
        rounding=settings.config.rounding,
        prefix=settings.config.invoice_prefix,
    ).for_agreement(agreement.agreement_id, agreement.site_id, tariff.code)
    builder.add_rated(rated.charges)
    builder.mark_quality(rated.quality)
    for note in rated.notes:
        builder.note(note)
    if settings.taxes and len(settings.taxes):
        builder.add_taxes(settings.taxes, account.tax_zone, period.last_day)
    return builder.build(sequence=sequence, issued_on=settings.issue_on or period.end_on, due_days=settings.due_days)


def run_billing(
    feed: Feed,
    period: BillingPeriod,
    options: BillingOptions | None = None,
    agreements: Sequence[Agreement] | None = None,
) -> BillingRun:
    """Bill every agreement that covers any day of ``period``."""

    settings = options or BillingOptions()
    run = BillingRun()
    candidates = agreements if agreements is not None else list(feed.reference.agreements)
    for sequence, agreement in enumerate(sorted(candidates, key=lambda a: a.agreement_id), start=1):
        if agreement.clipped_to(period.start_on, period.end_on) is None:
            continue
        try:
            invoice = bill_agreement(feed, agreement, period, settings, sequence, run.diagnostics)
        except (BillingError, RatingError) as exc:
            run.skipped.append((agreement.agreement_id, str(exc)))
            run.diagnostics.error(
                "billing.failed",
                exc.message,
                agreement_id=agreement.agreement_id,
                period=period.label,
            )
            continue
        run.invoices.append(invoice)
        if invoice.is_estimated:
            run.diagnostics.warning(
                "billing.estimated",
                "invoice contains estimated data",
                invoice_id=invoice.invoice_id,
            )
    return run
