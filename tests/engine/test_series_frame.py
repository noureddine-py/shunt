"""The interval series container."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from shunt.core.errors import SeriesError
from shunt.core.identity import ChannelKey
from shunt.core.units import Unit
from shunt.domain.quality import Quality
from shunt.domain.reading import IntervalRecord
from shunt.engine.series.frame import IntervalSeries
from tests.builders import channel_key, instant, series

UTC = timezone.utc


class TestConstruction:
    def test_start_must_be_on_the_grid(self):
        with pytest.raises(SeriesError):
            IntervalSeries(datetime(2026, 1, 1, 0, 10, tzinfo=UTC), 30, (1,))

    def test_start_must_be_aware(self):
        with pytest.raises(SeriesError):
            IntervalSeries(datetime(2026, 1, 1), 30, (1,))

    def test_resolution_must_divide_a_day(self):
        with pytest.raises(SeriesError):
            IntervalSeries(instant(), 7, (1,))

    def test_qualities_default_to_actual(self):
        assert series([1, 2, 3]).qualities == (Quality.ACTUAL,) * 3

    def test_qualities_must_match_the_values(self):
        with pytest.raises(SeriesError):
            IntervalSeries(instant(), 60, (1, 2), (Quality.ACTUAL,))

    def test_blank_series_is_entirely_missing(self):
        blank = IntervalSeries.blank(instant(), instant(hour=3), 60)
        assert blank.count == 3
        assert blank.worst_quality() is Quality.MISSING
        assert not blank.is_complete()

    def test_range_must_be_a_whole_number_of_intervals(self):
        with pytest.raises(SeriesError):
            IntervalSeries.blank(instant(), instant(hour=1, minute=10), 60)

    def test_constant_refuses_a_negative_count(self):
        with pytest.raises(SeriesError):
            IntervalSeries.constant(instant(), 60, -1)


class TestFromRecords:
    def test_sparse_records_become_a_dense_series(self):
        key = channel_key()
        records = [
            IntervalRecord(key, instant(hour=0), 60, 1),
            IntervalRecord(key, instant(hour=2), 60, 3),
        ]
        built = IntervalSeries.from_records(records)
        assert built.count == 3
        assert built.qualities[1] is Quality.MISSING
        assert built.values[2] == Decimal(3)

    def test_duplicate_records_are_refused(self):
        key = channel_key()
        records = [
            IntervalRecord(key, instant(hour=0), 60, 1),
            IntervalRecord(key, instant(hour=0), 60, 2),
        ]
        with pytest.raises(SeriesError) as info:
            IntervalSeries.from_records(records)
        assert "duplicate" in str(info.value)

    def test_record_duration_must_match_the_resolution(self):
        key = channel_key()
        records = [IntervalRecord(key, instant(), 30, 1)]
        with pytest.raises(SeriesError):
            IntervalSeries.from_records(records, resolution_minutes=60)

    def test_records_outside_the_window_are_dropped(self):
        key = channel_key()
        records = [
            IntervalRecord(key, instant(hour=0), 60, 1),
            IntervalRecord(key, instant(hour=5), 60, 9),
        ]
        built = IntervalSeries.from_records(records, start=instant(), end=instant(hour=2))
        assert built.count == 2 and built.billable_total().value == Decimal(1)

    def test_an_empty_call_needs_an_explicit_shape(self):
        with pytest.raises(SeriesError):
            IntervalSeries.from_records([])


class TestAccess:
    def test_index_of_and_value_at(self):
        built = series([1, 2, 3])
        assert built.index_of(instant(hour=1, minute=30)) == 1
        assert built.value_at(instant(hour=2)) == Decimal(3)
        assert built.quality_at(instant()) is Quality.ACTUAL

    def test_instants_outside_the_series_are_rejected(self):
        built = series([1, 2, 3])
        assert not built.covers(instant(hour=3))
        with pytest.raises(SeriesError):
            built.value_at(instant(hour=3))

    def test_negative_indexing_works_like_a_sequence(self):
        built = series([1, 2, 3])
        assert built.at(-1).value == Decimal(3)
        with pytest.raises(SeriesError):
            built.at(5)

    def test_iteration_yields_intervals_in_order(self):
        starts = [interval.start for interval in series([1, 2, 3])]
        assert starts == [instant(), instant(hour=1), instant(hour=2)]

    def test_end_and_duration_follow_the_count(self):
        built = series([1, 2, 3])
        assert built.end == instant(hour=3)
        assert built.duration == timedelta(hours=3)
        assert built.hours_per_interval == Decimal(1)


class TestDerivation:
    def test_slice_clips_to_the_grid(self):
        built = series([1, 2, 3, 4])
        sliced = built.slice_between(instant(minute=30), instant(hour=2, minute=30))
        assert sliced.start == instant()
        assert sliced.values == (Decimal(1), Decimal(2), Decimal(3))

    def test_slice_outside_the_range_is_empty(self):
        built = series([1, 2, 3])
        assert built.slice_between(instant(hour=5), instant(hour=6)).is_empty

    def test_head_and_tail(self):
        built = series([1, 2, 3, 4])
        assert built.head(2).values == (Decimal(1), Decimal(2))
        assert built.tail(2).values == (Decimal(3), Decimal(4))

    def test_concat_requires_contiguity(self):
        first = series([1, 2])
        second = series([3], start=instant(hour=2))
        assert first.concat(second).count == 3
        with pytest.raises(SeriesError):
            first.concat(series([9], start=instant(hour=5)))

    def test_concat_refuses_mismatched_units(self):
        first = series([1])
        second = series([2], start=instant(hour=1)).with_unit(Unit.KW)
        with pytest.raises(SeriesError):
            first.concat(second)

    def test_extend_to_pads_with_missing(self):
        built = series([1, 2]).extend_to(instant(hour=4))
        assert built.count == 4
        assert built.qualities[-1] is Quality.MISSING

    def test_replace_at_changes_one_interval(self):
        built = series([1, 2, 3]).replace_at(1, 9, Quality.EDITED)
        assert built.values[1] == Decimal(9)
        assert built.qualities[1] is Quality.EDITED
        with pytest.raises(SeriesError):
            built.replace_at(9, 1)

    def test_map_values_keeps_the_shape(self):
        built = series([1, 2, 3]).map_values(lambda value: value * 2)
        assert built.values == (Decimal(2), Decimal(4), Decimal(6))

    def test_with_key_and_unit(self):
        built = series([1]).with_key(ChannelKey.of("M-9", "1")).with_unit(Unit.KW)
        assert str(built.key) == "M-9:1" and built.unit is Unit.KW


class TestSummary:
    def test_totals_ignore_unusable_intervals(self):
        built = series([1, 2, 3]).replace_at(1, 99, Quality.MISSING)
        assert built.total().value == Decimal(103)
        assert built.billable_total().value == Decimal(4)

    def test_maximum_and_minimum_use_billable_values_only(self):
        built = series([1, 99, 3]).replace_at(1, 99, Quality.SUSPECT)
        assert built.maximum() == Decimal(3)
        assert built.minimum() == Decimal(1)

    def test_empty_series_summaries_are_zero(self):
        empty = IntervalSeries.empty(instant(), 60)
        assert empty.maximum() == Decimal(0) and empty.is_empty

    def test_to_records_round_trips(self):
        built = series([1, 2], key=channel_key())
        records = built.to_records()
        assert len(records) == 2
        assert IntervalSeries.from_records(list(records)).values == built.values

    def test_to_records_needs_a_key(self):
        with pytest.raises(SeriesError):
            series([1]).to_records()

    def test_describe_mentions_the_window(self):
        text = series([1, 2], key=channel_key()).describe()
        assert "M-1:1" in text and "2x60min" in text
