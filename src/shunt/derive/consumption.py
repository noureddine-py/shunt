"""Consumption from cumulative register reads.

A register read is a dial position, not an amount of energy.  Turning a run of
reads into consumption means taking each consecutive pair, unwinding any
rollover, applying the channel multiplier, and carrying the worse of the two
reads' qualities onto the result — a span that starts from an estimated read is
an estimated span however good the closing read is.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from shunt.core.errors import MeterError
from shunt.core.units import Quantity
from shunt.domain.channel import Channel
from shunt.domain.quality import Quality
from shunt.domain.reading import RegisterRead

__all__ = ["ConsumptionSpan", "spans_from_reads", "total_consumption", "consumption_between"]


@dataclass(frozen=True, slots=True)
class ConsumptionSpan:
    """Energy recorded between two reads of the same register."""

    channel_id: str
    meter_id: str
    start_on: date
    end_on: date
    quantity: Quantity
    quality: Quality
    opening: Decimal
    closing: Decimal
    rolled_over: bool = False
    #: The register went down by so little that unwinding it as a rollover
    #: implies more than half the dial in one span: more likely a misread, a
    #: correction or an unrecorded meter exchange than real consumption.
    rollover_doubtful: bool = False

    @property
    def days(self) -> int:
        return (self.end_on - self.start_on).days

    @property
    def is_estimated(self) -> bool:
        return self.quality.is_derived

    def daily_average(self) -> Quantity:
        if self.days <= 0:
            return Quantity.zero(self.quantity.unit)
        return self.quantity / Decimal(self.days)

    @property
    def covered_until(self) -> date:
        """The end of the days this span's energy was used on.

        Two reads taken on the same day (a customer read after a scheduled
        one, say) make a span with no days between them, but the energy
        between the two dial positions was still used, on that day. Such a
        span covers its one day; every other span covers ``[start_on, end_on)``.
        """

        return self.end_on if self.end_on > self.start_on else self.start_on + timedelta(days=1)

    @property
    def covered_days(self) -> int:
        return (self.covered_until - self.start_on).days

    def overlap_days(self, start: date, end: date) -> int:
        lower = max(self.start_on, start)
        upper = min(self.covered_until, end)
        return max(0, (upper - lower).days)

    def prorated_to(self, start: date, end: date) -> Quantity:
        """The share of this span that falls inside ``[start, end)``."""

        overlap = self.overlap_days(start, end)
        if overlap == 0:
            return Quantity.zero(self.quantity.unit)
        if overlap == self.covered_days:
            return self.quantity
        # Multiply before dividing: (q * days_in) / days is exact for the
        # common case where the split lands on a whole number of kilowatt
        # hours, while q * (days_in / days) is not.
        return Quantity(
            self.quantity.value * Decimal(overlap) / Decimal(self.covered_days), self.quantity.unit
        )

    def describe(self) -> str:
        rollover = " (rolled over)" if self.rolled_over else ""
        if self.rollover_doubtful:
            rollover = " (doubtful rollover)"
        return (
            f"{self.meter_id}:{self.channel_id} {self.start_on.isoformat()}..{self.end_on.isoformat()} "
            f"{self.quantity.format()} [{self.quality.label}]{rollover}"
        )


def spans_from_reads(reads: Sequence[RegisterRead], channel: Channel) -> tuple[ConsumptionSpan, ...]:
    """Turn an unordered run of reads on one channel into consumption spans."""

    for read in reads:
        if read.key != channel.key:
            raise MeterError(
                "read belongs to a different channel",
                expected=str(channel.key),
                found=str(read.key),
            )
    ordered = sorted(reads, key=lambda read: read.sort_key())
    spans: list[ConsumptionSpan] = []
    for previous, current in zip(ordered, ordered[1:]):
        if current.read_on == previous.read_on and current.register == previous.register:
            continue
        raw = current.advance_from(previous, channel.rollover)
        rolled = current.register < previous.register
        doubtful = rolled and raw * 2 > channel.rollover
        quality = previous.quality.combine(current.quality)
        if not previous.read_type.is_measured or not current.read_type.is_measured:
            quality = quality.combine(Quality.ESTIMATED)
        if doubtful:
            # Billed as read, but flagged so the invoice is reviewed rather
            # than sent with a near-full turn of the dial as actual energy.
            quality = quality.combine(Quality.SUSPECT)
        spans.append(
            ConsumptionSpan(
                channel_id=channel.channel_id,
                meter_id=channel.meter_id,
                start_on=previous.read_on,
                end_on=current.read_on,
                quantity=channel.scale(raw),
                quality=quality,
                opening=previous.register,
                closing=current.register,
                rolled_over=rolled,
                rollover_doubtful=doubtful,
            )
        )
    return tuple(spans)


def total_consumption(spans: Sequence[ConsumptionSpan], unit=None) -> Quantity:
    """Add spans together, keeping the unit of the first."""

    if not spans:
        raise MeterError("no consumption spans to total")
    target = unit or spans[0].quantity.unit
    total = Quantity.zero(target)
    for span in spans:
        total = total + span.quantity
    return total


def consumption_between(
    spans: Sequence[ConsumptionSpan],
    start: date,
    end: date,
) -> tuple[Quantity, Quality]:
    """Consumption inside ``[start, end)``, prorating the spans that straddle it.

    Register data has no shape inside a span, so a span that crosses the
    boundary is split by days.  The quality returned is the worst of every span
    that contributed, because a period part-filled from an estimated read is
    itself estimated.
    """

    if end < start:
        raise MeterError("range runs backwards", start=start.isoformat(), end=end.isoformat())
    if not spans:
        return Quantity.zero(), Quality.MISSING
    unit = spans[0].quantity.unit
    total = Quantity.zero(unit)
    quality = Quality.ACTUAL
    contributed = False
    for span in spans:
        share = span.prorated_to(start, end)
        if share.is_zero and span.overlap_days(start, end) == 0:
            continue
        contributed = True
        total = total + share
        quality = quality.combine(span.quality)
        if span.overlap_days(start, end) != span.covered_days:
            quality = quality.combine(Quality.ESTIMATED)
    if not contributed:
        return Quantity.zero(unit), Quality.MISSING
    return total, quality
