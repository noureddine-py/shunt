"""Identifiers, registries, diagnostics, hashing and delimited text."""

from decimal import Decimal

import pytest

from shunt.core.diagnostics import Diagnostic, DiagnosticLog, Severity
from shunt.core.errors import DataError, IngestError, ValidationError
from shunt.core.hashing import canonical, combine, fingerprint, short_fingerprint
from shunt.core.identity import ChannelKey, Identifier, is_valid_id, normalise_id
from shunt.core.registry import Registry
from shunt.ingest.textio import encode_row, parse_delimited, read_records, write_delimited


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


class TestDiagnostics:
    def test_severity_orders_and_parses(self):
        assert Severity.INFO < Severity.ERROR
        assert Severity.parse("Warning") is Severity.WARNING
        with pytest.raises(ValidationError):
            Severity.parse("panic")

    def test_log_collects_and_counts(self):
        log = DiagnosticLog()
        log.info("a", "first")
        log.warning("b", "second", site_id="S-1")
        log.error("c", "third")
        assert log.counts() == {"info": 1, "warning": 1, "error": 1}
        assert log.has_errors and log.worst is Severity.ERROR
        assert log.by_code()["b"] == 1

    def test_context_drops_none_values(self):
        log = DiagnosticLog()
        entry = log.warning("b", "second", site_id="S-1", meter_id=None)
        assert entry.context == {"site_id": "S-1"}

    def test_raise_if_errors_reports_the_first(self):
        log = DiagnosticLog()
        log.error("c", "the bad thing")
        with pytest.raises(ValidationError) as info:
            log.raise_if_errors()
        assert "the bad thing" in str(info.value)

    def test_at_least_filters_by_severity(self):
        log = DiagnosticLog([Diagnostic("a", Severity.INFO, "x"), Diagnostic("b", Severity.ERROR, "y")])
        assert len(log.at_least(Severity.WARNING)) == 1

    def test_render_puts_one_entry_on_each_line(self):
        log = DiagnosticLog()
        log.info("a", "first")
        log.info("b", "second")
        assert len(log.render().splitlines()) == 2


class TestHashing:
    def test_canonical_is_stable_across_equal_values(self):
        assert canonical(Decimal("1.50")) == canonical(Decimal("1.5"))
        assert canonical({"b": 1, "a": 2}) == canonical({"a": 2, "b": 1})

    def test_fingerprint_changes_with_content(self):
        assert fingerprint("a") != fingerprint("b")
        assert len(short_fingerprint("a")) == 12

    def test_combine_ignores_order(self):
        assert combine(["a", "b"]) == combine(["b", "a"])


class TestTextIo:
    def test_reads_a_header_and_rows(self):
        header, rows = read_records("a,b\n1,2\n3,4\n")
        assert header == ["a", "b"]
        assert rows[1].require("b") == "4"
        assert rows[0].line == 2

    def test_quoted_fields_may_contain_separators_and_newlines(self):
        text = 'a,b\n"one, two","line\nbreak"\n'
        _, rows = read_records(text)
        assert rows[0].get("a") == "one, two"
        assert rows[0].get("b") == "line\nbreak"

    def test_doubled_quotes_are_literal(self):
        _, rows = read_records('a\n"say ""hi"""\n')
        assert rows[0].get("a") == 'say "hi"'

    def test_row_width_must_match_the_header(self):
        with pytest.raises(IngestError):
            read_records("a,b\n1\n")

    def test_required_columns_are_checked_up_front(self):
        with pytest.raises(IngestError):
            read_records("a\n1\n", required=("a", "b"))

    def test_duplicate_columns_are_rejected(self):
        with pytest.raises(IngestError):
            read_records("a,a\n1,2\n")

    def test_missing_header_is_an_error(self):
        with pytest.raises(IngestError):
            read_records("\n")

    def test_unterminated_quote_is_an_error(self):
        with pytest.raises(IngestError):
            list(parse_delimited('a\n"open\n'))

    def test_required_field_must_not_be_blank(self):
        _, rows = read_records("a,b\n1,\n")
        with pytest.raises(IngestError):
            rows[0].require("b")
        assert rows[0].optional("b") is None
        assert not rows[0].has("b")

    def test_encode_quotes_only_when_needed(self):
        assert encode_row(["a", "b,c", 'd"e']) == 'a,"b,c","d""e"'

    def test_write_round_trips(self):
        text = write_delimited(["a", "b"], [["1", "2"], ["3", "4"]])
        header, rows = read_records(text)
        assert header == ["a", "b"] and len(rows) == 2

    def test_write_checks_row_width(self):
        with pytest.raises(IngestError):
            write_delimited(["a", "b"], [["1"]])
