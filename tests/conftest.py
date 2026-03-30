"""Shared fixtures.

The suite is deliberately light on fixtures: most tests build the two or
three objects they need in the test itself, because a test that reads top to
bottom is worth more than one that saves four lines.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from shunt.config import EngineConfig, lookup_zone
from shunt.core.identity import ChannelKey
from shunt.model.calendarspec import DaySchedule, Season, TouCalendar, TouWindow
from shunt.model.enums import DayType, PeriodKind
from shunt.model.quality import Quality
from shunt.series.frame import IntervalSeries

UTC = timezone.utc


@pytest.fixture
def utc_zone():
    return lookup_zone("UTC")


@pytest.fixture
def eastern_zone():
    return lookup_zone("NA_EASTERN")


@pytest.fixture
def config(utc_zone):
    return EngineConfig(zone=utc_zone, resolution_minutes=60)


def instant(year=2026, month=1, day=1, hour=0, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def series(values, start=None, resolution=60, key=None, quality=Quality.ACTUAL):
    """A dense series from a list of numbers."""

    return IntervalSeries.from_values(
        start or instant(),
        resolution,
        values,
        quality=quality,
        key=key,
    )


def daily_series(days=3, per_hour=1, start=None, resolution=60):
    """A repeating flat-ish daily shape, useful for aggregation tests."""

    shape = [per_hour * (2 if 8 <= hour < 20 else 1) for hour in range(24)]
    values = []
    for day in range(days):
        values.extend(value + day for value in shape)
    return series(values, start=start, resolution=resolution)


def two_period_calendar(code="TOU"):
    """A calendar with a single season and a peak window from noon to eight."""

    return TouCalendar(
        code=code,
        seasons=(Season("ALLYEAR", 1, 1, 12, 31),),
        schedules=(
            DaySchedule(
                "ALLYEAR",
                DayType.WEEKDAY,
                (
                    TouWindow("OFF", PeriodKind.OFF_PEAK, 0, 720),
                    TouWindow("PEAK", PeriodKind.ON_PEAK, 720, 1200),
                    TouWindow("OFF", PeriodKind.OFF_PEAK, 1200, 1440),
                ),
            ),
            DaySchedule(
                "ALLYEAR",
                DayType.WEEKEND,
                (TouWindow("OFF", PeriodKind.OFF_PEAK, 0, 1440),),
            ),
        ),
    )


def channel_key(meter="M-1", channel="1"):
    return ChannelKey.of(meter, channel)
