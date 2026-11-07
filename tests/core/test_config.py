"""Engine configuration."""

import pytest

from shunt.core.config import DEFAULT_CONFIG, ZONE_LIBRARY, EngineConfig, lookup_zone
from shunt.core.errors import ConfigError


def test_default_config_is_utc_and_half_hourly():
    assert DEFAULT_CONFIG.zone.name == "UTC"
    assert DEFAULT_CONFIG.resolution_minutes == 30
    assert DEFAULT_CONFIG.intervals_per_day == 48


def test_lookup_zone_is_forgiving_about_punctuation():
    assert lookup_zone("na-eastern") is ZONE_LIBRARY["NA_EASTERN"]
    assert lookup_zone("NA/Central").name == "NA_CENTRAL"


def test_lookup_zone_names_the_alternatives():
    with pytest.raises(ConfigError) as info:
        lookup_zone("mars")
    assert "known" in info.value.context


def test_resolution_must_divide_a_day():
    with pytest.raises(ConfigError):
        EngineConfig(resolution_minutes=7)


def test_rounding_mode_is_checked():
    with pytest.raises(ConfigError):
        EngineConfig(rounding="towards_the_utility")


def test_currency_must_be_three_letters():
    with pytest.raises(ConfigError):
        EngineConfig(currency="DOLLAR")


def test_replace_returns_a_new_config():
    changed = DEFAULT_CONFIG.replace(resolution_minutes=15)
    assert changed.intervals_per_day == 96
    assert DEFAULT_CONFIG.resolution_minutes == 30


def test_from_mapping_resolves_a_named_zone():
    config = EngineConfig.from_mapping({"zone": "eu_central", "resolution_minutes": "60"})
    assert config.zone.name == "EU_CENTRAL"
    assert config.resolution_minutes == 60


def test_from_mapping_rejects_unknown_keys():
    with pytest.raises(ConfigError):
        EngineConfig.from_mapping({"vat": 20})


def test_describe_mentions_the_essentials():
    text = DEFAULT_CONFIG.describe()
    assert "currency=USD" in text and "zone=UTC" in text
