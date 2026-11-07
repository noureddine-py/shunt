"""Shared fixtures.

The suite is deliberately light on fixtures: most tests build the two or
three objects they need in the test itself, because a test that reads top to
bottom is worth more than one that saves four lines.  What lives here is the
sample feed, which is expensive to load, and the small builders that would
otherwise be copied into every module.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from shunt.core.config import EngineConfig, lookup_zone
from shunt.core.identity import ChannelKey
from shunt.domain.calendar import DaySchedule, Season, TouCalendar, TouWindow
from shunt.domain.enums import DayType, PeriodKind
from shunt.domain.quality import Quality
from shunt.engine.series.frame import IntervalSeries
from shunt.ingest.catalog import DirectorySource, MappingSource, load_feed

SAMPLE_DIR = Path(__file__).resolve().parent.parent / "examples" / "sample_utility"

UTC = timezone.utc


@pytest.fixture(scope="session")
def sample_feed():
    """The checked-in example feed, loaded once for the whole session."""

    return load_feed(DirectorySource(SAMPLE_DIR))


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


def minimal_feed(**overrides):
    """A tiny in-memory feed that loads without diagnostics."""

    files = {
        "sites": "site_id,name\nS-1,Test Site\n",
        "meters": "meter_id,site_id\nM-1,S-1\n",
        "channels": "meter_id,channel_id,resolution_minutes\nM-1,1,60\n",
        "accounts": "account_id,name\nA-1,Test Account\n",
        "agreements": (
            "agreement_id,account_id,site_id,tariff_code,start_on\n"
            "AG-1,A-1,S-1,FLAT,2020-01-01\n"
        ),
        "tariffs": (
            "tariff_code,effective_from,component_code,component_kind,rate,basis\n"
            "FLAT,2020-01-01,SC,fixed,0.40,day\n"
            "FLAT,2020-01-01,EN,energy,0.15,\n"
        ),
    }
    files.update(overrides)
    return load_feed(MappingSource(files))


#: A four-step pattern whose mean is one.  Perfectly constant data trips the
#: flatline rule, which is correct behaviour and a nuisance in a fixture.
_SHAPE = (1.0, 1.5, 0.5, 1.0)


def interval_rows(count, value=1.0, start=None, meter="M-1", channel="1", resolution=60):
    """Rows for an ``intervals.csv`` covering ``count`` intervals.

    The values vary around ``value`` and average exactly ``value``, so a total
    is still easy to predict in a test.
    """

    cursor = start or instant()
    lines = ["meter_id,channel_id,start,value"]
    for index in range(count):
        reading = value * _SHAPE[index % len(_SHAPE)]
        lines.append(f"{meter},{channel},{cursor.strftime('%Y-%m-%dT%H:%M:%SZ')},{reading}")
        cursor += timedelta(minutes=resolution)
    return "\n".join(lines) + "\n"
