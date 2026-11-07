"""Registries: keyed collections that refuse a duplicate and name what is missing."""


import pytest

from shunt.core.errors import DataError
from shunt.core.registry import Registry


class TestRegistry:
    def test_add_and_require(self):
        registry: Registry[str, int] = Registry("thing")
        registry.add("A", 1)
        assert registry.require("A") == 1
        assert registry.get("B") is None

    def test_duplicate_is_rejected_unless_replacing(self):
        registry: Registry[str, int] = Registry("thing")
        registry.add("A", 1)
        with pytest.raises(DataError):
            registry.add("A", 2)
        registry.add("A", 2, replace=True)
        assert registry.require("A") == 2

    def test_missing_key_names_the_label(self):
        registry: Registry[str, int] = Registry("widget")
        with pytest.raises(DataError) as info:
            registry.require("A")
        assert "widget" in str(info.value)

    def test_freeze_blocks_further_writes(self):
        registry: Registry[str, int] = Registry("thing")
        registry.add("A", 1)
        registry.freeze()
        with pytest.raises(DataError):
            registry.add("B", 2)
        assert registry.frozen

    def test_from_iterable_uses_a_key_function(self):
        registry = Registry.from_iterable("word", ["alpha", "beta"], key=lambda word: word[0])
        assert registry.require("a") == "alpha"
        assert len(registry) == 2

    def test_group_by_and_filter(self):
        registry = Registry.from_iterable("word", ["ant", "ape", "bee"], key=lambda w: w)
        grouped = registry.group_by(lambda word: word[0])
        assert sorted(grouped) == ["a", "b"]
        assert registry.filter(lambda word: word.endswith("e")) == ["ape", "bee"]
