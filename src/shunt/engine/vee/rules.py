"""Validation rules.

"VEE" — validate, estimate, edit — is the pipeline every utility runs between
the head-end system and the bill.  This module is the first letter: a set of
rules, each of which looks at a series and says which intervals it does not
believe.

A rule never deletes data.  It marks intervals :data:`Quality.SUSPECT` and
writes a diagnostic; the estimation stage decides what to put in their place.
That separation is deliberate, because the decision to *replace* a reading is
an operational one and needs an audit trail.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from shunt.core.diagnostics import DiagnosticLog, Severity
from shunt.core.units import Dimension, to_decimal
from shunt.domain.channel import Channel
from shunt.domain.enums import Direction
from shunt.domain.quality import Quality
from shunt.engine.series.frame import IntervalSeries

__all__ = [
    "ValidationContext",
    "RuleOutcome",
    "ValidationRule",
    "MissingDataRule",
    "NegativeValueRule",
    "SpikeRule",
    "FlatlineRule",
    "CapacityRule",
    "ZeroRunRule",
    "DEFAULT_RULES",
    "ValidationReport",
    "run_rules",
]


@dataclass(frozen=True, slots=True)
class ValidationContext:
    """What the rules need to know beyond the series itself."""

    channel: Channel | None = None
    spike_multiple: Decimal = Decimal("4")
    spike_window: int = 48
    flatline_length: int = 12
    zero_run_length: int = 96
    capacity_kw: Decimal | None = None

    @property
    def resolution_hours(self) -> Decimal:
        """The channel's interval length in hours, or half an hour if unknown.

        Rules that need the length of an interval should ask the series,
        which always knows it; this is the channel's declared figure.
        """

        minutes = self.channel.resolution_minutes if self.channel and self.channel.resolution_minutes else 30
        return Decimal(minutes) / Decimal(60)


@dataclass(frozen=True, slots=True)
class RuleOutcome:
    """The intervals one rule objected to."""

    code: str
    message: str
    indices: tuple[int, ...]
    severity: Severity = Severity.WARNING
    quality: Quality | None = Quality.SUSPECT

    @property
    def count(self) -> int:
        return len(self.indices)

    @property
    def triggered(self) -> bool:
        return bool(self.indices)

    def apply(self, series: IntervalSeries) -> IntervalSeries:
        """Downgrade the flagged intervals, leaving the values untouched."""

        if not self.indices or self.quality is None:
            return series
        flagged = set(self.indices)
        qualities = [
            quality.combine(self.quality) if index in flagged else quality
            for index, quality in enumerate(series.qualities)
        ]
        return series.with_values(series.values, qualities)

    def describe(self) -> str:
        return f"{self.code}: {self.message} ({self.count} intervals)"


class ValidationRule:
    """Base class: a named check over a series."""

    code = "rule"
    message = "rule triggered"
    severity = Severity.WARNING
    quality: Quality | None = Quality.SUSPECT

    def check(self, series: IntervalSeries, context: ValidationContext) -> RuleOutcome:
        raise NotImplementedError  # pragma: no cover - abstract

    def _outcome(self, indices: Sequence[int], message: str | None = None) -> RuleOutcome:
        return RuleOutcome(
            code=self.code,
            message=message or self.message,
            indices=tuple(indices),
            severity=self.severity,
            quality=self.quality,
        )


class MissingDataRule(ValidationRule):
    """Intervals the head-end never delivered."""

    code = "vee.missing"
    message = "interval is missing"
    severity = Severity.WARNING
    quality = None  # already missing; nothing to downgrade

    def check(self, series: IntervalSeries, context: ValidationContext) -> RuleOutcome:
        indices = [index for index, quality in enumerate(series.qualities) if quality is Quality.MISSING]
        return self._outcome(indices)


class NegativeValueRule(ValidationRule):
    """Negative consumption on an import channel.

    Only an import channel is checked.  An export channel records generation,
    and a net channel records import minus export, which is negative for
    every interval a rooftop array out-produces the house.
    """

    code = "vee.negative"
    message = "import channel recorded a negative value"
    severity = Severity.ERROR

    def check(self, series: IntervalSeries, context: ValidationContext) -> RuleOutcome:
        if context.channel is not None and context.channel.direction is not Direction.IMPORT:
            return self._outcome(())
        indices = [
            index
            for index, (value, quality) in enumerate(zip(series.values, series.qualities))
            if quality.billable and value < 0
        ]
        return self._outcome(indices)


class SpikeRule(ValidationRule):
    """Values far above the local average, which usually mean a pulse error.

    Export channels are exempt.  Generation is zero for half of every day, so
    the local mean of a solar channel sits far below its midday output and
    every sunny afternoon would be flagged.
    """

    code = "vee.spike"
    message = "value is far above the local average"

    def check(self, series: IntervalSeries, context: ValidationContext) -> RuleOutcome:
        if context.channel is not None and context.channel.is_export:
            return self._outcome(())
        multiple = to_decimal(context.spike_multiple)
        if multiple <= 0 or series.count < 2:
            return self._outcome(())
        window = max(2, context.spike_window)
        indices: list[int] = []
        for index, (value, quality) in enumerate(zip(series.values, series.qualities)):
            if not quality.billable:
                continue
            lower = max(0, index - window)
            upper = min(series.count, index + window + 1)
            neighbours = [
                other
                for position, (other, mark) in enumerate(
                    zip(series.values[lower:upper], series.qualities[lower:upper]), start=lower
                )
                if mark.billable and position != index
            ]
            if not neighbours:
                continue
            average = sum(neighbours, Decimal(0)) / Decimal(len(neighbours))
            if average <= 0:
                continue
            if value > average * multiple:
                indices.append(index)
        return self._outcome(indices, f"value exceeds {multiple}x the local average")


class FlatlineRule(ValidationRule):
    """A run of identical non-zero values, which usually means a stuck register."""

    code = "vee.flatline"
    message = "identical values repeat for too long"

    def check(self, series: IntervalSeries, context: ValidationContext) -> RuleOutcome:
        length = max(2, context.flatline_length)
        indices: list[int] = []
        run_start = 0
        for index in range(1, series.count + 1):
            same = (
                index < series.count
                and series.values[index] == series.values[index - 1]
                and series.qualities[index].billable
                and series.qualities[index - 1].billable
                and series.values[index] != 0
            )
            if same:
                continue
            if index - run_start >= length and series.values[run_start] != 0:
                indices.extend(range(run_start, index))
            run_start = index
        return self._outcome(indices, f"{length} or more identical values in a row")


class ZeroRunRule(ValidationRule):
    """A long run of exact zeroes, which may be an outage or a dead meter.

    A run is consecutive billable intervals that are all zero.  Each step
    checks both neighbours, as the flatline rule does: checking only the
    newer one let a run absorb the non-zero or missing interval before it,
    and a run that begins with a non-zero value is never reported.
    """

    code = "vee.zero_run"
    message = "consumption is zero for an implausibly long run"
    severity = Severity.INFO
    quality = None

    def check(self, series: IntervalSeries, context: ValidationContext) -> RuleOutcome:
        length = max(2, context.zero_run_length)
        indices: list[int] = []
        run_start = 0
        for index in range(1, series.count + 1):
            same = (
                index < series.count
                and series.values[index] == 0
                and series.values[index - 1] == 0
                and series.qualities[index].billable
                and series.qualities[index - 1].billable
            )
            if same:
                continue
            if index - run_start >= length and series.values[run_start] == 0:
                indices.extend(range(run_start, index))
            run_start = index
        return self._outcome(indices, f"{length} or more zero intervals in a row")


class CapacityRule(ValidationRule):
    """Demand above what the connection can physically deliver.

    The limit is a power, so what it is compared with depends on what the
    series holds.  An energy interval is turned into average power over the
    series' own resolution (the series knows it; the channel may not be
    given), a demand or apparent-power reading is compared as it stands, and
    reactive energy, which a kW rating says nothing about, is not checked.
    Values are scaled to kWh or kW first, so a channel recorded in Wh is not
    flagged for reading a thousand times higher.
    """

    code = "vee.capacity"
    message = "interval implies more power than the connection can deliver"
    severity = Severity.ERROR

    def check(self, series: IntervalSeries, context: ValidationContext) -> RuleOutcome:
        if context.capacity_kw is None:
            return self._outcome(())
        capacity = to_decimal(context.capacity_kw)
        unit = series.unit
        if unit.dimension is Dimension.ENERGY:
            limit = capacity * series.hours_per_interval
        elif unit.dimension in (Dimension.POWER, Dimension.APPARENT_POWER):
            limit = capacity
        else:
            return self._outcome(())
        indices = [
            index
            for index, (value, quality) in enumerate(zip(series.values, series.qualities))
            if quality.billable and value * unit.scale > limit
        ]
        return self._outcome(indices, f"interval exceeds {context.capacity_kw} kW")


#: The rules run when a caller does not choose its own set.
DEFAULT_RULES: tuple[ValidationRule, ...] = (
    MissingDataRule(),
    NegativeValueRule(),
    CapacityRule(),
    SpikeRule(),
    FlatlineRule(),
    ZeroRunRule(),
)


@dataclass(frozen=True, slots=True)
class ValidationReport:
    """The result of running a set of rules over one series."""

    series: IntervalSeries
    outcomes: tuple[RuleOutcome, ...] = field(default_factory=tuple)

    @property
    def triggered(self) -> tuple[RuleOutcome, ...]:
        return tuple(outcome for outcome in self.outcomes if outcome.triggered)

    @property
    def flagged_intervals(self) -> int:
        flagged: set[int] = set()
        for outcome in self.outcomes:
            if outcome.quality is not None:
                flagged.update(outcome.indices)
        return len(flagged)

    def outcome(self, code: str) -> RuleOutcome | None:
        for outcome in self.outcomes:
            if outcome.code == code:
                return outcome
        return None

    def describe(self) -> str:
        if not self.triggered:
            return "no rules triggered"
        return "; ".join(outcome.describe() for outcome in self.triggered)


def run_rules(
    series: IntervalSeries,
    context: ValidationContext | None = None,
    rules: Sequence[ValidationRule] = DEFAULT_RULES,
    log: DiagnosticLog | None = None,
) -> ValidationReport:
    """Run every rule and return the series with the flags applied.

    Rules see the *original* series, not each other's output, so one rule
    marking an interval suspect cannot hide it from the next rule.
    """

    settings = context or ValidationContext()
    outcomes = tuple(rule.check(series, settings) for rule in rules)
    flagged = series
    for outcome in outcomes:
        flagged = outcome.apply(flagged)
        if outcome.triggered and log is not None:
            log.record(
                outcome.code,
                outcome.severity,
                outcome.message,
                channel=str(series.key) if series.key else None,
                intervals=outcome.count,
                first=(series.start + series.resolution * outcome.indices[0]).isoformat(),
            )
    return ValidationReport(flagged, outcomes)
