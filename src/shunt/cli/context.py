"""The state one command-line invocation works from.

Loading a feed is the expensive part of any command, so it happens once, in
:func:`build_context`, and every command receives the result.  The context
also owns output: commands return text or call :meth:`CliContext.emit`, and
nothing in the engine writes to standard output directly.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import TextIO

from shunt.billing.runner import BillingOptions
from shunt.billing.taxes import TaxTable
from shunt.core.config import DEFAULT_CONFIG, EngineConfig, lookup_zone
from shunt.core.diagnostics import DiagnosticLog
from shunt.core.errors import CliError
from shunt.core.identity import normalise_id
from shunt.core.timeutil import parse_date
from shunt.domain.agreement import Agreement
from shunt.domain.feed import Feed
from shunt.ingest.catalog import DirectorySource, load_feed

__all__ = ["CliContext", "build_context", "resolve_period"]


@dataclass(slots=True)
class CliContext:
    """Everything a command needs, assembled once."""

    feed: Feed
    config: EngineConfig = DEFAULT_CONFIG
    taxes: TaxTable = field(default_factory=TaxTable)
    verbose: bool = False
    writer: Callable[[str], None] = print
    #: ``"json"`` when the command should write a document, not a report.
    output_format: str = "text"

    @property
    def wants_json(self) -> bool:
        return self.output_format == "json"

    @property
    def reference(self):
        return self.feed.reference

    @property
    def diagnostics(self) -> DiagnosticLog:
        return self.feed.diagnostics

    def billing_options(self, demand_window: int = 30) -> BillingOptions:
        return BillingOptions(
            config=self.config,
            taxes=self.taxes,
            vee=self._vee_base(),
            demand_window_minutes=demand_window,
        )

    def emit(self, text: str = "") -> None:
        self.writer(text)

    def require_agreement(self, agreement_id: str) -> Agreement:
        agreement = self.reference.agreements.get(normalise_id(agreement_id, "agreement id"))
        if agreement is None:
            raise CliError(
                "no such agreement",
                agreement_id=agreement_id,
                known=[item.agreement_id for item in self.reference.agreements][:5],
            )
        return agreement

    def vee_settings(self, key):
        """The VEE settings every command uses for one channel.

        Billing, settlement and the ``vee`` command must agree on what the
        pipeline does to a channel, or ``vee`` shows an operator a result the
        bill was never computed from.  This is the one place they come from.
        """

        return self._vee_base().for_channel(self.reference.channel(key))

    def _vee_base(self):
        """VEE settings before a channel is known; billing adds the channel itself."""

        from shunt.vee.estimate import EstimationPolicy
        from shunt.vee.pipeline import VeeSettings

        return VeeSettings(estimation=EstimationPolicy(zone=self.config.zone))

    def channel_series(self, key, start: date, end: date, clean: bool = True):
        """The series for one channel over a local date range."""

        from shunt.ingest.readings import series_for_channel
        from shunt.vee.pipeline import run_vee

        channel = self.reference.channel(key)
        records = self.feed.intervals_by_channel()
        series = series_for_channel(
            records,
            channel,
            self.config.zone.day_start(start),
            self.config.zone.day_start(end),
        )
        if not clean:
            return series
        return run_vee(series, self.vee_settings(key)).final

    def site_series(self, site_id: str, start: date, end: date, clean: bool = True):
        """The summed import energy of every interval channel at a site."""

        from shunt.domain.enums import ChannelKind, Direction
        from shunt.series.ops import sum_series

        parts = []
        for channel in self.reference.channels_for_site(site_id):
            if not channel.is_interval:
                continue
            if channel.kind is not ChannelKind.ENERGY or channel.direction is Direction.EXPORT:
                continue
            parts.append(self.channel_series(channel.key, start, end, clean))
        if not parts:
            raise CliError("site has no interval energy channels", site_id=site_id)
        return sum_series(parts)

    def describe(self) -> str:
        return f"{self.feed.describe()} [{self.config.describe()}]"


def build_context(
    data_dir: str,
    zone: str | None = None,
    currency: str | None = None,
    resolution: int | None = None,
    verbose: bool = False,
    writer: Callable[[str], None] | None = None,
    stream: TextIO | None = None,
    encoding: str = "utf-8",
    output_format: str = "text",
) -> CliContext:
    """Load a feed from ``data_dir`` and assemble the context around it."""

    changes: dict[str, object] = {}
    if zone:
        changes["zone"] = lookup_zone(zone)
    if currency:
        changes["currency"] = currency.upper()
    if resolution:
        changes["resolution_minutes"] = int(resolution)
    config = DEFAULT_CONFIG.replace(**changes) if changes else DEFAULT_CONFIG

    source = DirectorySource(data_dir, encoding=encoding)
    feed = load_feed(source)
    if writer is None:
        if stream is not None:
            def writer(text: str = "") -> None:
                stream.write(text + "\n")
        else:
            writer = print
    return CliContext(feed=feed, config=config, verbose=verbose, writer=writer, output_format=output_format)


def resolve_period(from_text: str | None, to_text: str | None, month: str | None) -> tuple[date, date]:
    """Turn ``--from/--to`` or ``--month`` into a half-open range of dates."""

    if month:
        if from_text or to_text:
            raise CliError("give either --month or --from/--to, not both")
        parts = month.strip().split("-")
        if len(parts) != 2:
            raise CliError("month must be written YYYY-MM", value=month)
        try:
            year, month_number = int(parts[0]), int(parts[1])
        except ValueError as exc:
            raise CliError("month must be written YYYY-MM", value=month) from exc
        if not 1 <= month_number <= 12:
            raise CliError("month out of range", value=month)
        try:
            start = date(year, month_number, 1)
            end = date(year + 1, 1, 1) if month_number == 12 else date(year, month_number + 1, 1)
        except ValueError as exc:
            raise CliError("month out of range", value=month) from exc
        return start, end
    if not from_text or not to_text:
        raise CliError("a period is required: pass --month, or both --from and --to")
    start = parse_date(from_text)
    end = parse_date(to_text)
    if end <= start:
        raise CliError("period ends on or before it starts", start=from_text, end=to_text)
    return start, end
