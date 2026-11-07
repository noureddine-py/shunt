"""Measuring: from a feed's interval records to the series a use case needs.

Billing, settlement, the analyses and the ``vee`` command all ask the same
question of a channel: what did it record over these local days, laid on a
dense grid, and what is left once validation, estimation and editing have run
with *that channel's* settings?  If each answered it separately they would
drift apart, and an operator would be shown a VEE result the bill was never
computed from.  :class:`MeterReader` is the one answer.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime

from shunt.core.diagnostics import DiagnosticLog
from shunt.core.errors import IngestError
from shunt.core.identity import ChannelKey
from shunt.core.timeutil import TimeZoneSpec
from shunt.domain.channel import Channel
from shunt.domain.enums import ChannelKind, Direction
from shunt.domain.feed import Feed
from shunt.domain.reading import IntervalRecord
from shunt.engine.series.frame import IntervalSeries
from shunt.engine.series.ops import sum_series
from shunt.engine.vee.pipeline import VeeOutcome, VeeSettings, run_vee

__all__ = ["MeterReader", "series_for_channel"]


class MeterReader:
    """Series for any channel or site of a feed, on one set of VEE settings.

    ``vee`` is the base settings; each channel is cleaned with
    ``vee.for_channel(channel)``, because several rules behave differently on
    an export channel or one with a declared capacity.  Days are local days in
    ``zone``, half-open.

    The feed's interval records are grouped by channel once, on first use, so
    a reader is meant to live as long as one run over an unchanging feed.
    """

    __slots__ = ("feed", "zone", "vee", "_records")

    def __init__(self, feed: Feed, zone: TimeZoneSpec, vee: VeeSettings) -> None:
        self.feed = feed
        self.zone = zone
        self.vee = vee
        self._records: dict[ChannelKey, tuple[IntervalRecord, ...]] | None = None

    @property
    def records(self) -> Mapping[ChannelKey, tuple[IntervalRecord, ...]]:
        if self._records is None:
            self._records = self.feed.intervals_by_channel()
        return self._records

    def settings_for(self, channel: Channel) -> VeeSettings:
        """The VEE settings this reader cleans ``channel`` with."""

        return self.vee.for_channel(channel)

    def raw(self, channel: Channel, start_on: date, end_on: date) -> IntervalSeries:
        """The channel's records over ``[start_on, end_on)``, gaps marked missing."""

        return self.raw_between(channel, self.zone.day_start(start_on), self.zone.day_start(end_on))

    def raw_between(self, channel: Channel, start: datetime, end: datetime) -> IntervalSeries:
        """As :meth:`raw`, between two instants rather than two local days."""

        return series_for_channel(self.records, channel, start, end)

    def outcome(
        self, channel: Channel, start_on: date, end_on: date, log: DiagnosticLog | None = None
    ) -> VeeOutcome:
        """Every stage of VEE over the channel, for showing what it did."""

        return run_vee(self.raw(channel, start_on, end_on), self.settings_for(channel), log=log)

    def clean_between(
        self, channel: Channel, start: datetime, end: datetime, log: DiagnosticLog | None = None
    ) -> IntervalSeries:
        """The channel after VEE, between two instants."""

        return run_vee(self.raw_between(channel, start, end), self.settings_for(channel), log=log).final

    def series(self, channel: Channel, start_on: date, end_on: date, clean: bool = True) -> IntervalSeries:
        """The channel over local days, after VEE unless ``clean`` is false."""

        if not clean:
            return self.raw(channel, start_on, end_on)
        return self.clean_between(channel, self.zone.day_start(start_on), self.zone.day_start(end_on))

    def site_imports(
        self, site_id: str, start_on: date, end_on: date, clean: bool = True
    ) -> IntervalSeries | None:
        """The summed import energy of every interval channel at a site.

        ``None`` when the site has no interval energy channel at all — a site
        read only by register, say — which is a normal state of affairs, not
        an error: settlement lists it as a data gap and the analyses skip it.
        """

        parts = [
            self.series(channel, start_on, end_on, clean)
            for channel in self.feed.reference.channels_for_site(site_id)
            if channel.is_interval
            and channel.kind is ChannelKind.ENERGY
            and channel.direction is not Direction.EXPORT
        ]
        return sum_series(parts) if parts else None


def series_for_channel(
    records: Mapping[ChannelKey, Sequence[IntervalRecord]],
    channel: Channel,
    start: datetime | None = None,
    end: datetime | None = None,
) -> IntervalSeries:
    """Build a dense series for one channel, gaps included.

    Asking for a channel with no data at all is not an error as long as the
    caller says what range it wanted: the result is a fully missing series,
    which validation and estimation can then act on.
    """

    items = records.get(channel.key, ())
    if not items:
        if start is None or end is None:
            raise IngestError("no interval data for channel", channel=str(channel.key))
        resolution = channel.resolution_minutes or 30
        return IntervalSeries.blank(start, end, resolution, channel.engineering_unit, channel.key)
    return IntervalSeries.from_records(
        list(items),
        start=start,
        end=end,
        resolution_minutes=channel.resolution_minutes,
        unit=channel.engineering_unit,
        key=channel.key,
    )
