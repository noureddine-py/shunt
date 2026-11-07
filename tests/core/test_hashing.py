"""Fingerprints: stable identities that do not depend on the salted built-in hash."""

from decimal import Decimal

from shunt.core.hashing import canonical, combine, fingerprint, short_fingerprint


class TestHashing:
    def test_canonical_is_stable_across_equal_values(self):
        assert canonical(Decimal("1.50")) == canonical(Decimal("1.5"))
        assert canonical({"b": 1, "a": 2}) == canonical({"a": 2, "b": 1})

    def test_fingerprint_changes_with_content(self):
        assert fingerprint("a") != fingerprint("b")
        assert len(short_fingerprint("a")) == 12

    def test_combine_ignores_order(self):
        assert combine(["a", "b"]) == combine(["b", "a"])
