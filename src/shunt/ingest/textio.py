"""Delimited-text reading and writing.

Meter data arrives as CSV from head-end systems that disagree about quoting,
so the reader here is deliberately strict and reports the physical line a
problem occurred on.  It follows RFC 4180: fields may be quoted, a doubled
quote inside a quoted field is a literal quote, and a newline inside quotes is
data rather than a record separator.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass

from shunt.core.errors import IngestError

__all__ = ["Row", "parse_delimited", "read_records", "write_delimited", "encode_row"]


@dataclass(frozen=True, slots=True)
class Row:
    """One record, with the header applied and its source line remembered."""

    line: int
    values: dict[str, str]

    def get(self, column: str, default: str = "") -> str:
        return self.values.get(column, default)

    def require(self, column: str) -> str:
        if column not in self.values:
            raise IngestError("missing column", column=column, line=self.line)
        value = self.values[column].strip()
        if not value:
            raise IngestError("empty value in required column", column=column, line=self.line)
        return value

    def optional(self, column: str) -> str | None:
        value = self.values.get(column, "").strip()
        return value or None

    def has(self, column: str) -> bool:
        return bool(self.values.get(column, "").strip())

    def __contains__(self, column: object) -> bool:
        return column in self.values


def _split_line(text: str, delimiter: str, line_number: int) -> list[str]:
    fields: list[str] = []
    current: list[str] = []
    quoted = False
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if quoted:
            if char == '"':
                if index + 1 < length and text[index + 1] == '"':
                    current.append('"')
                    index += 2
                    continue
                quoted = False
                index += 1
                continue
            current.append(char)
            index += 1
            continue
        if char == '"':
            if current and "".join(current).strip():
                raise IngestError("quote in the middle of a field", line=line_number)
            quoted = True
            index += 1
            continue
        if char == delimiter:
            fields.append("".join(current))
            current = []
            index += 1
            continue
        current.append(char)
        index += 1
    if quoted:
        raise IngestError("unterminated quoted field", line=line_number)
    fields.append("".join(current))
    return fields


def parse_delimited(text: str, delimiter: str = ",") -> Iterator[tuple[int, list[str]]]:
    """Yield ``(line number, fields)`` for every record in ``text``."""

    if len(delimiter) != 1:
        raise IngestError("delimiter must be a single character", delimiter=delimiter)
    buffer: list[str] = []
    start_line = 1
    for number, raw in enumerate(text.splitlines(), start=1):
        if buffer:
            buffer.append(raw)
            joined = "\n".join(buffer)
        else:
            start_line = number
            joined = raw
        if joined.count('"') % 2:
            buffer = [joined]
            continue
        buffer = []
        if not joined.strip():
            continue
        yield start_line, _split_line(joined, delimiter, start_line)
    if buffer:
        raise IngestError("unterminated quoted field at end of input", line=start_line)


def read_records(
    text: str,
    delimiter: str = ",",
    required: Sequence[str] = (),
) -> tuple[list[str], list[Row]]:
    """Parse ``text`` into a header and a list of :class:`Row`."""

    rows: list[Row] = []
    header: list[str] | None = None
    for line_number, fields in parse_delimited(text, delimiter):
        if header is None:
            # A byte-order mark on the first column is common in exports from
            # Windows tooling and would otherwise rename that column.
            header = [name.strip().lstrip("\ufeff").lower() for name in fields]
            duplicates = sorted({name for name in header if header.count(name) > 1})
            if duplicates:
                raise IngestError("duplicate column names", columns=duplicates)
            missing = [name for name in required if name not in header]
            if missing:
                raise IngestError("missing required columns", columns=missing)
            continue
        if len(fields) != len(header):
            raise IngestError(
                "wrong number of fields",
                line=line_number,
                expected=len(header),
                found=len(fields),
            )
        rows.append(Row(line_number, dict(zip(header, fields))))
    if header is None:
        raise IngestError("input has no header row")
    return header, rows


def encode_row(values: Iterable[str], delimiter: str = ",") -> str:
    """Render one record, quoting only the fields that need it."""

    encoded: list[str] = []
    for value in values:
        text = "" if value is None else str(value)
        if any(ch in text for ch in (delimiter, '"', "\n", "\r")):
            text = '"' + text.replace('"', '""') + '"'
        encoded.append(text)
    return delimiter.join(encoded)


def write_delimited(
    header: Sequence[str],
    rows: Iterable[Sequence[str]],
    delimiter: str = ",",
) -> str:
    """Render a header and rows as a delimited document ending in a newline."""

    lines = [encode_row(header, delimiter)]
    width = len(header)
    for index, row in enumerate(rows):
        values = list(row)
        if len(values) != width:
            raise IngestError("row width does not match the header", row=index, expected=width, found=len(values))
        lines.append(encode_row(values, delimiter))
    return "\n".join(lines) + "\n"
