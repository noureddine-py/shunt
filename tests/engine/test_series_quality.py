"""Gaps and quality summaries."""

from decimal import Decimal

import pytest

from shunt.core.errors import SeriesError
from shunt.domain.quality import Quality
from shunt.engine.series.frame import IntervalSeries
from shunt.engine.series.gaps import (
    coverage_ratio,
    find_gaps,
    gap_minutes,
    has_gap_longer_than,
    longest_gap,
)
from shunt.engine.series.quality import (
    billable_fraction,
    downgrade,
    estimated_share,
    mark_where,
    mask,
    require_billable,
    summarise,
)
from tests.builders import instant, series


def gapped():
    built = series([1, 2, 3, 4, 5, 6])
    return built.replace_at(1, 0, Quality.MISSING).replace_at(2, 0, Quality.MISSING).replace_at(4, 0, Quality.MISSING)


class TestGaps:
    def test_runs_are_collapsed(self):
        gaps = find_gaps(gapped())
        assert [(gap.start_index, gap.length) for gap in gaps] == [(1, 2), (4, 1)]

    def test_gap_geometry(self):
        gap = find_gaps(gapped())[0]
        assert gap.start == instant(hour=1)
        assert gap.end == instant(hour=3)
        assert gap.minutes == 120 and gap.hours == 2.0
        assert gap.contains_index(2) and not gap.contains_index(3)

    def test_a_trailing_gap_is_closed(self):
        built = series([1, 2]).replace_at(1, 0, Quality.MISSING)
        assert find_gaps(built)[0].end_index == 2

    def test_longest_gap_and_minutes(self):
        assert longest_gap(gapped()).length == 2
        assert gap_minutes(gapped()) == 180
        assert has_gap_longer_than(gapped(), 1)
        assert not has_gap_longer_than(gapped(), 2)

    def test_no_gaps_means_no_result(self):
        assert find_gaps(series([1, 2])) == ()
        assert longest_gap(series([1, 2])) is None

    def test_coverage_ratio(self):
        assert coverage_ratio(gapped()) == 0.5
        assert coverage_ratio(IntervalSeries.empty(instant(), 60)) == 0.0

    def test_suspect_can_be_treated_as_a_gap(self):
        built = series([1, 2]).replace_at(0, 1, Quality.SUSPECT)
        assert find_gaps(built) == ()
        assert len(find_gaps(built, (Quality.MISSING, Quality.SUSPECT))) == 1


class TestQualitySummary:
    def test_report_counts_gaps_and_coverage(self):
        report = summarise(gapped())
        assert report.interval_count == 6
        assert report.gap_count == 2
        assert report.missing_intervals == 3
        assert report.coverage == 0.5
        assert not report.is_complete
        assert report.longest_gap_intervals == 2

    def test_clean_series_reports_complete(self):
        report = summarise(series([1, 2]))
        assert report.is_complete and report.coverage == 1.0
        assert "2 intervals" in report.describe()

    def test_empty_report_describes_itself(self):
        assert summarise(IntervalSeries.empty(instant(), 60)).describe() == "empty series"

    def test_mark_where_downgrades_matching_intervals(self):
        built = mark_where(series([1, 9, 1]), lambda interval: interval.value > 5, Quality.SUSPECT)
        assert built.qualities[1] is Quality.SUSPECT
        assert built.qualities[0] is Quality.ACTUAL

    def test_downgrade_applies_a_floor(self):
        built = downgrade(series([1, 2]), Quality.ESTIMATED)
        assert set(built.qualities) == {Quality.ESTIMATED}

    def test_mask_selects_by_quality(self):
        assert mask(gapped(), (Quality.MISSING,)) == (False, True, True, False, True, False)

    def test_billable_fraction_and_estimated_share(self):
        assert billable_fraction(gapped()) == Decimal("0.5")
        built = series([10, 10]).replace_at(1, 10, Quality.ESTIMATED)
        assert estimated_share(built) == Decimal("0.5")
        assert estimated_share(series([0, 0])) == Decimal(0)

    def test_require_billable_raises_on_a_gap(self):
        with pytest.raises(SeriesError):
            require_billable(gapped())

    def test_require_billable_can_refuse_estimates(self):
        built = series([1, 2]).replace_at(0, 1, Quality.ESTIMATED)
        require_billable(built)
        with pytest.raises(SeriesError):
            require_billable(built, allow_estimated=False)
