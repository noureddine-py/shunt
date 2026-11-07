"""Fixtures shared by the whole suite.

What lives here is what is expensive to build or awkward to name: the sample
feed, loaded once per session, and the zones and configuration most rating
tests start from.  Plain builders are in :mod:`tests.builders`.
"""

from __future__ import annotations

import pytest

from shunt.core.config import EngineConfig, lookup_zone
from shunt.ingest.catalog import DirectorySource, load_feed
from tests.builders import SAMPLE_DIR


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
