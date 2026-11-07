"""Readings as they arrive: cumulative register reads and interval records."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from shunt.core.errors import MeterError
from shunt.core.identity import ChannelKey
from shunt.core.timeutil import UTC
from shunt.core.units import to_decimal

from .enums import ReadType
from .quality import Quality

__all__ = ["RegisterRead", "IntervalRecord"]


@dataclass(frozen=True, slots=True, order=False)
class RegisterRead:
    """A cumulative dial reading taken from a register on a given day."""

    key: ChannelKey
    read_on: date
    register: Decimal
    read_type: ReadType = ReadType.ACTUAL
    quality: Quality = Quality.ACTUAL
    read_at: datetime | None = None
    source: str = ""

    def __post_init__(self) -> None:
        register = to_decimal(self.register)
        if register < 0:
            raise MeterError("register reading is negative", channel=str(self.key), value=str(register))
        object.__setattr__(self, "register", register)
        if self.read_at is not None and self.read_at.tzinfo is None:
            object.__setattr__(self, "read_at", self.read_at.replace(tzinfo=UTC))

    @property
    def is_measured(self) -> bool:
        return self.read_type.is_measured and self.quality.is_measured

    @property
    def is_billable(self) -> bool:
        return self.quality.billable

    def sort_key(self) -> tuple[str, str, date, int]:
        """Reads on the same day order finals last, so a swap-out closes cleanly."""

        return (self.key.meter_id, self.key.channel_id, self.read_on, 1 if self.read_type.closes_a_period else 0)

    def advance_from(self, previous: RegisterRead, rollover: Decimal) -> Decimal:
        """Raw dial advance since ``previous``, unwinding a register rollover."""

        if previous.key != self.key:
            raise MeterError(
                "cannot take an advance across channels",
                left=str(previous.key),
                right=str(self.key),
            )
        if self.read_on < previous.read_on:
            raise MeterError(
                "reads are out of order",
                channel=str(self.key),
                earlier=self.read_on.isoformat(),
                later=previous.read_on.isoformat(),
            )
        difference = self.register - previous.register
        if difference >= 0:
            return difference
        if rollover <= 0:
            raise MeterError("channel has no rollover point", channel=str(self.key))
        if previous.register >= rollover:
            raise MeterError(
                "register reading exceeds the dial capacity",
                channel=str(self.key),
                value=str(previous.register),
            )
        return difference + rollover

    def days_since(self, previous: RegisterRead) -> int:
        return (self.read_on - previous.read_on).days

    def describe(self) -> str:
        return f"{self.key} {self.read_on.isoformat()} {self.register} [{self.read_type.label}]"


@dataclass(frozen=True, slots=True, order=False)
class IntervalRecord:
    """One interval of measured data, stamped with the instant it starts at."""

    key: ChannelKey
    start: datetime
    duration_minutes: int
    value: Decimal
    quality: Quality = Quality.ACTUAL
    source: str = ""

    def __post_init__(self) -> None:
        if self.start.tzinfo is None:
            raise MeterError("interval start must be timezone aware", channel=str(self.key))
        object.__setattr__(self, "start", self.start.astimezone(UTC))
        if self.duration_minutes <= 0:
            raise MeterError(
                "interval duration must be positive",
                channel=str(self.key),
                minutes=self.duration_minutes,
            )
        object.__setattr__(self, "value", to_decimal(self.value))

    @property
    def duration(self) -> timedelta:
        return timedelta(minutes=self.duration_minutes)

    @property
    def end(self) -> datetime:
        return self.start + self.duration

    @property
    def midpoint(self) -> datetime:
        return self.start + self.duration / 2

    @property
    def is_billable(self) -> bool:
        return self.quality.billable

    def contains(self, instant: datetime) -> bool:
        return self.start <= instant < self.end

    def sort_key(self) -> tuple[str, str, datetime]:
        return (self.key.meter_id, self.key.channel_id, self.start)

    def with_value(self, value: object, quality: Quality | None = None) -> IntervalRecord:
        return IntervalRecord(
            key=self.key,
            start=self.start,
            duration_minutes=self.duration_minutes,
            value=to_decimal(value),
            quality=quality or self.quality,
            source=self.source,
        )

    def describe(self) -> str:
        return f"{self.key} {self.start.isoformat()} +{self.duration_minutes}min {self.value} [{self.quality.label}]"
