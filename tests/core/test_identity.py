"""Identifiers, registries, diagnostics, hashing and delimited text."""


import pytest

from shunt.core.errors import DataError
from shunt.core.identity import ChannelKey, Identifier, is_valid_id, normalise_id


class TestIdentity:
    def test_normalise_upper_cases_and_collapses_whitespace(self):
        assert normalise_id("  meter 12 ") == "METER_12"

    def test_normalise_rejects_odd_characters(self):
        with pytest.raises(DataError):
            normalise_id("meter/12")

    def test_normalise_rejects_empty(self):
        with pytest.raises(DataError):
            normalise_id("   ")

    def test_is_valid_id_never_raises(self):
        assert is_valid_id("M-1") and not is_valid_id("")

    def test_channel_key_parses_and_renders(self):
        key = ChannelKey.parse("m-1:2")
        assert key == ChannelKey("M-1", "2")
        assert str(key) == "M-1:2"

    def test_channel_key_needs_both_halves(self):
        with pytest.raises(DataError):
            ChannelKey.parse("M-1")

    def test_identifier_carries_its_kind(self):
        identifier = Identifier.of("s-1", "site id")
        assert identifier.value == "S-1" and identifier.kind == "site id"
