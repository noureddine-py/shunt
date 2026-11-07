"""The strict RFC 4180 reader and writer feed files go through."""


import pytest

from shunt.core.errors import IngestError
from shunt.ingest.textio import encode_row, parse_delimited, read_records, write_delimited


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
