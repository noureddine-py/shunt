"""The VEE pipeline: validate, then estimate, then edit — in that order.

The order is not arbitrary.  Validation has to run on raw data, or a rule
sees an estimate and believes it.  Estimation has to run before edits, or a
hand-entered value gets overwritten by an interpolation.  Edits run last
because a human looking at the estimated series is the final authority.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace

from shunt.core.diagnostics import DiagnosticLog
from shunt.engine.series.frame import IntervalSeries
from shunt.engine.series.quality import QualityReport, summarise

from .edits import Edit, EditResult, apply_edits
from .estimate import EstimationPolicy, EstimationResult, estimate
from .rules import DEFAULT_RULES, ValidationContext, ValidationReport, ValidationRule, run_rules

__all__ = ["VeeSettings", "VeeOutcome", "run_vee"]


@dataclass(frozen=True, slots=True)
class VeeSettings:
    """How the three stages behave for one channel."""

    validation: ValidationContext = field(default_factory=ValidationContext)
    rules: tuple[ValidationRule, ...] = DEFAULT_RULES
    estimation: EstimationPolicy = field(default_factory=EstimationPolicy)
    apply_edits: bool = True

    def for_channel(self, channel) -> VeeSettings:
        """The same settings, with the rules told which channel they are on.

        Several rules behave differently for an export channel or one with a
        declared capacity, and the runner knows which channel it is working on
        while the caller who built the settings did not.
        """

        return VeeSettings(
            validation=replace(self.validation, channel=channel),
            rules=self.rules,
            estimation=self.estimation,
            apply_edits=self.apply_edits,
        )

    def without_estimation(self) -> VeeSettings:
        from .estimate import EstimationMethod

        return VeeSettings(
            validation=self.validation,
            rules=self.rules,
            estimation=EstimationPolicy(method=EstimationMethod.NONE),
            apply_edits=self.apply_edits,
        )


@dataclass(frozen=True, slots=True)
class VeeOutcome:
    """Every intermediate series, so a reviewer can see what each stage did."""

    raw: IntervalSeries
    validated: IntervalSeries
    estimated: IntervalSeries
    final: IntervalSeries
    validation: ValidationReport
    estimation: EstimationResult
    edits: EditResult
    quality: QualityReport

    @property
    def is_billable(self) -> bool:
        """True when nothing is left missing or suspect after the pipeline."""

        return self.final.is_complete()

    @property
    def changed_intervals(self) -> int:
        return sum(
            1
            for before, after in zip(self.raw.values, self.final.values)
            if before != after
        )

    def describe(self) -> str:
        return (
            f"{self.validation.describe()} | {self.estimation.describe()} | "
            f"{self.edits.describe()} | {self.quality.describe()}"
        )


def run_vee(
    series: IntervalSeries,
    settings: VeeSettings | None = None,
    history: IntervalSeries | None = None,
    edits: Sequence[Edit] = (),
    log: DiagnosticLog | None = None,
) -> VeeOutcome:
    """Run the whole pipeline over one channel's series."""

    config = settings or VeeSettings()
    validation = run_rules(series, config.validation, config.rules, log)
    estimation = estimate(validation.series, config.estimation, history)
    if config.apply_edits and edits:
        edit_result = apply_edits(estimation.series, edits, log)
    else:
        edit_result = EditResult(estimation.series)
    final = edit_result.series
    return VeeOutcome(
        raw=series,
        validated=validation.series,
        estimated=estimation.series,
        final=final,
        validation=validation,
        estimation=estimation,
        edits=edit_result,
        quality=summarise(final),
    )
