"""Rendering data-quality findings."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from shunt.core.diagnostics import DiagnosticLog, Severity
from shunt.engine.series.frame import IntervalSeries
from shunt.engine.series.gaps import find_gaps
from shunt.engine.series.quality import QualityReport, summarise
from shunt.engine.vee.pipeline import VeeOutcome

from .table import Column, Table, key_values

__all__ = ["render_quality", "render_diagnostics", "render_vee", "render_gap_table"]


def render_quality(report: QualityReport, title: str = "data quality") -> str:
    """A quality report as a block of labelled figures."""

    return key_values(
        [
            ("Report", title),
            ("Intervals", report.interval_count),
            ("Mix", report.mix.describe()),
            ("Coverage", f"{report.coverage:.2%}"),
            ("Gaps", report.gap_count),
            ("Longest gap", f"{report.longest_gap_intervals} intervals"),
            ("Worst quality", report.worst.label),
        ]
    )


def render_gap_table(series: IntervalSeries, title: str = "gaps") -> str:
    """Every gap in a series, with when it started and how long it ran."""

    table = Table(
        (Column("from"), Column("to"), Column("intervals", "right"), Column("minutes", "right"), Column("quality")),
        title=title,
    )
    gaps = find_gaps(series)
    for gap in gaps:
        table.add(gap.start.isoformat(), gap.end.isoformat(), gap.length, gap.minutes, gap.quality.label)
    if not gaps:
        return f"{title}\n(none)"
    return table.render()


def render_diagnostics(log: DiagnosticLog, minimum: Severity = Severity.INFO) -> str:
    """Diagnostics as a table, worst first."""

    entries = [entry for entry in log if minimum <= entry.severity]
    if not entries:
        return "no diagnostics"
    table = Table(
        (Column("severity"), Column("code"), Column("message"), Column("context")),
        title=f"{len(entries)} diagnostics",
    )
    for entry in sorted(entries, key=lambda item: -item.severity.rank):
        context = ", ".join(f"{key}={value}" for key, value in sorted(entry.context.items()))
        table.add(entry.severity.label, entry.code, entry.message, context)
    return table.render()


def render_vee(outcome: VeeOutcome, channel: str = "") -> str:
    """What the VEE pipeline did to one channel."""

    header = key_values(
        [
            ("Channel", channel or (str(outcome.raw.key) if outcome.raw.key else "-")),
            ("Period", f"{outcome.raw.start.isoformat()}..{outcome.raw.end.isoformat()}"),
            ("Intervals", outcome.raw.count),
            ("Changed", outcome.changed_intervals),
            ("Billable", "yes" if outcome.is_billable else "no"),
        ]
    )
    rules = Table((Column("rule"), Column("intervals", "right"), Column("message")), title="validation")
    for result in outcome.validation.outcomes:
        if result.triggered:
            rules.add(result.code, result.count, result.message)
    estimation = Table((Column("gap"), Column("method"), Column("intervals", "right")), title="estimation")
    for filled in outcome.estimation.filled:
        estimation.add(filled.gap.start.isoformat(), filled.method.label, filled.intervals)

    parts = [header, "", rules.render() if not rules.is_empty else "validation\n(nothing triggered)"]
    parts.append("")
    parts.append(estimation.render() if not estimation.is_empty else "estimation\n(nothing filled)")
    if outcome.edits.changes or outcome.edits.rejected:
        parts.append("")
        parts.append(_render_edits(outcome))
    parts.append("")
    parts.append(render_quality(outcome.quality, "after"))
    return "\n".join(parts)


def _render_edits(outcome: VeeOutcome) -> str:
    """Every edit in the order it was applied, with what it replaced."""

    table = Table(
        (Column("interval"), Column("before", "right"), Column("after", "right"), Column("by"), Column("reason")),
        title="edits",
    )
    for change in outcome.edits.changes:
        edit = change.edit
        table.add(
            edit.start.isoformat(),
            f"{change.previous_value} {change.previous_quality.label}",
            f"{edit.value} {edit.quality.label}",
            edit.author or "-",
            edit.reason or "-",
        )
    lines = [table.render()] if not table.is_empty else ["edits", "=====", "(none applied)"]
    lines.extend(f"rejected {edit.start.isoformat()}: {why}" for edit, why in outcome.edits.rejected)
    return "\n".join(lines)


def render_coverage_summary(series_by_channel: Mapping[str, IntervalSeries]) -> str:
    """One row per channel: how much of it can be billed."""

    table = Table(
        (Column("channel"), Column("intervals", "right"), Column("coverage", "right"), Column("worst")),
        title="coverage",
    )
    for channel, series in series_by_channel.items():
        report = summarise(series)
        table.add(channel, report.interval_count, f"{report.coverage:.1%}", report.worst.label)
    return table.render()


def worst_channels(series_by_channel: Mapping[str, IntervalSeries], limit: int = 5) -> Iterable[str]:
    """The channels with the least usable data, worst first."""

    scored = [(summarise(series).coverage, channel) for channel, series in series_by_channel.items()]
    return [channel for _, channel in sorted(scored)[:limit]]
