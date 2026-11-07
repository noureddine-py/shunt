"""The names ``shunt`` exports are the supported way in; keep them working."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import shunt

ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DIR = ROOT / "examples" / "sample_utility"


def test_every_exported_name_resolves():
    missing = [name for name in shunt.__all__ if not hasattr(shunt, name)]
    assert not missing


def test_a_month_bills_and_a_feeder_settles_through_the_top_level_names_alone():
    feed = shunt.load_feed(shunt.DirectorySource(SAMPLE_DIR))
    period = shunt.BillingPeriod(date(2026, 1, 1), date(2026, 1, 16))
    run = shunt.run_billing(feed, period, shunt.BillingOptions())
    assert run.count == len(feed.reference.agreements)
    statement = shunt.settle_feeder(feed, "F-01", period.start_on, period.end_on, shunt.Quantity("1600"))
    assert statement.feeder_id == "F-01"


def test_the_version_is_the_one_the_package_is_built_with():
    declared = re.search(r'^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(), re.M)
    assert declared is not None and declared.group(1) == shunt.__version__
