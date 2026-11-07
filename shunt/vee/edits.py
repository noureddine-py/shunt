"""Manual edits.

An edit is a human overruling the meter.  It is the last step of VEE and the
one that has to be auditable: who changed what, when, and why.  Edits are
data, not method calls — they are loaded, applied and reported like anything
else, and applying the same edit twice produces the same series.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from ..core.diagnostics import DiagnosticLog
from ..core.identity import ChannelKey
from ..errors import DataError
from ..model.quality import Quality
from ..series.frame import IntervalSeries
from ..timeutil import UTC
from ..units import to_decimal

__all__ = ["Edit", "EditLog", "EditResult", "apply_edits"]


@dataclass(frozen=True, slots=True)
class Edit:
    """One interval, replaced by hand.

    ``quality`` may be any usable quality except ``ACTUAL``.  A value typed
    in by a person is not a measurement, and marking it as one would let a
    correction pass downstream as metered data.
    """

    key: ChannelKey
    start: datetime
    value: Decimal
    reason: str = ""
    author: str = ""
    recorded_on: date | None = None
    quality: Quality = Quality.EDITED

    def __post_init__(self) -> None:
        if self.start.tzinfo is None:
            raise DataError("edit start must be timezone aware", channel=str(self.key))
        object.__setattr__(self, "start", self.start.astimezone(UTC))
        object.__setattr__(self, "value", to_decimal(self.value))
        if self.quality.is_absent:
            raise DataError("an edit must supply a usable value", channel=str(self.key))
        if self.quality.is_measured:
            raise DataError(
                "an edit cannot be marked as a measurement",
                channel=str(self.key),
                quality=self.quality.label,
            )

    def describe(self) -> str:
        who = self.author or "unknown"
        return f"{self.key} {self.start.isoformat()} := {self.value} by {who} ({self.reason or 'no reason given'})"


class EditLog:
    """Edits, kept in the order they were recorded."""

    __slots__ = ("_edits",)

    def __init__(self, edits: Iterable[Edit] = ()) -> None:
        self._edits: list[Edit] = list(edits)

    def add(self, edit: Edit) -> Edit:
        self._edits.append(edit)
        return edit

    def for_channel(self, key: ChannelKey) -> tuple[Edit, ...]:
        return tuple(edit for edit in self._edits if edit.key == key)

    def between(self, start: datetime, end: datetime) -> tuple[Edit, ...]:
        return tuple(edit for edit in self._edits if start <= edit.start < end)

    @property
    def edits(self) -> tuple[Edit, ...]:
        return tuple(self._edits)

    def __iter__(self):
        return iter(self._edits)

    def __len__(self) -> int:
        return len(self._edits)


@dataclass(frozen=True, slots=True)
class EditResult:
    """The edited series, plus the edits that could not be applied."""

    series: IntervalSeries
    applied: tuple[Edit, ...] = field(default_factory=tuple)
    rejected: tuple[tuple[Edit, str], ...] = field(default_factory=tuple)

    @property
    def changed(self) -> int:
        return len(self.applied)

    def describe(self) -> str:
        if not self.applied and not self.rejected:
            return "no edits"
        parts = [f"applied {len(self.applied)} edits"]
        if self.rejected:
            parts.append(f"rejected {len(self.rejected)}")
        return ", ".join(parts)


def apply_edits(
    series: IntervalSeries,
    edits: Sequence[Edit],
    log: DiagnosticLog | None = None,
) -> EditResult:
    """Apply every edit that lands inside ``series``.

    An edit for an interval the series does not contain is rejected rather
    than ignored: it usually means the wrong period was loaded, and silently
    dropping it would leave the operator believing the correction was made.
    So is an edit stamped between two interval boundaries, which names an
    interval of some other length and would otherwise land on whichever
    interval of this series contains the instant.
    """

    values = list(series.values)
    qualities = list(series.qualities)
    applied: list[Edit] = []
    rejected: list[tuple[Edit, str]] = []

    for edit in edits:
        if series.key is not None and edit.key != series.key:
            rejected.append((edit, "edit belongs to a different channel"))
            continue
        if not series.covers(edit.start):
            rejected.append((edit, "edit is outside the series"))
            continue
        index = series.index_of(edit.start)
        if series.start + series.resolution * index != edit.start:
            rejected.append((edit, "edit does not start on an interval boundary"))
            continue
        values[index] = edit.value
        qualities[index] = edit.quality
        applied.append(edit)

    if log is not None:
        for edit in applied:
            log.info("vee.edit_applied", "interval replaced by hand", channel=str(edit.key), at=edit.start.isoformat())
        for edit, why in rejected:
            log.warning("vee.edit_rejected", why, channel=str(edit.key), at=edit.start.isoformat())

    return EditResult(series.with_values(values, qualities), tuple(applied), tuple(rejected))
