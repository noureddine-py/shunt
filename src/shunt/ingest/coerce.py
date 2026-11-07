"""Coercing text into domain values.

Every field read from a file passes through here.  The functions raise
:class:`~shunt.core.errors.IngestError` with the column and line attached rather
than returning ``None``, because a silently defaulted field is the hardest
kind of billing bug to find months later.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from typing import TypeVar

from shunt.core.errors import DataError, IngestError, ShuntError
from shunt.core.identity import normalise_id
from shunt.core.timeutil import parse_date, parse_instant
from shunt.core.units import to_decimal

from .textio import Row

__all__ = [
    "field_decimal",
    "field_int",
    "field_bool",
    "field_date",
    "field_instant",
    "field_enum",
    "field_text",
    "field_id",
    "optional_decimal",
    "optional_date",
    "optional_int",
    "located",
    "reject_duplicates",
]

T = TypeVar("T")

_TRUE = {"1", "true", "t", "yes", "y", "on"}
_FALSE = {"0", "false", "f", "no", "n", "off"}


def _fail(row: Row, column: str, message: str, value: str) -> IngestError:
    return IngestError(message, column=column, line=row.line, value=value)


@contextmanager
def located(row: Row) -> Iterator[None]:
    """Attach the row's physical line to any error raised while building from it.

    The model classes validate themselves on construction and know nothing
    about files, so a site disconnected before it was connected is reported
    with its id but not its line.  Building each record inside this block
    gives the operator the line to open the file at.
    """

    try:
        yield
    except ShuntError as exc:
        if "line" in exc.context:
            raise
        raise exc.with_context(line=row.line) from exc


def reject_duplicates(entries: Sequence[tuple[str, int]], label: str) -> None:
    """Refuse a file in which one identifier appears on more than one row.

    ``entries`` pairs each identifier with the line it was read from, so the
    error can name the lines of the repeats and not only the value.
    """

    first_seen: dict[str, int] = {}
    repeats: dict[str, list[int]] = {}
    for value, line in entries:
        if value in first_seen:
            repeats.setdefault(value, [first_seen[value]]).append(line)
        else:
            first_seen[value] = line
    if repeats:
        values = sorted(repeats)[:5]
        raise IngestError(
            "duplicate rows",
            column=label,
            values=values,
            lines=[line for value in values for line in repeats[value]],
        )


def field_text(row: Row, column: str, default: str | None = None) -> str:
    value = row.values.get(column, "").strip()
    if not value:
        if default is None:
            raise _fail(row, column, "required field is empty", value)
        return default
    return value


def field_id(row: Row, column: str, kind: str = "identifier") -> str:
    """An identifier, normalised exactly as the model will normalise it.

    Readers group rows and look records up by identifier before the model
    objects exist.  Doing that on ``strip().upper()`` while the model uses
    :func:`~shunt.core.identity.normalise_id` makes ``TOU RES`` and
    ``TOU_RES`` two keys for one calendar, and a holiday filed under one is
    never found by the other.
    """

    raw = field_text(row, column)
    try:
        return normalise_id(raw, kind)
    except DataError as exc:
        raise _fail(row, column, exc.message, raw) from exc


def field_decimal(row: Row, column: str, default: Decimal | None = None) -> Decimal:
    """A number from one column; ``NaN`` and ``Infinity`` are refused.

    :class:`~decimal.Decimal` parses both, and exports written by numerical
    tools spell a missing reading ``nan``.  Letting one through would put a
    value on the grid that every later comparison raises on, far from the
    line that caused it.  A missing reading belongs in the quality column.
    """

    raw = row.values.get(column, "").strip()
    if not raw:
        if default is None:
            raise _fail(row, column, "required number is empty", raw)
        return default
    try:
        value = to_decimal(raw)
    except DataError as exc:
        raise _fail(row, column, "not a number", raw) from exc
    if not value.is_finite():
        raise _fail(row, column, "not a finite number", raw)
    return value


def optional_decimal(row: Row, column: str) -> Decimal | None:
    raw = row.values.get(column, "").strip()
    if not raw:
        return None
    return field_decimal(row, column)


def field_int(row: Row, column: str, default: int | None = None) -> int:
    raw = row.values.get(column, "").strip()
    if not raw:
        if default is None:
            raise _fail(row, column, "required integer is empty", raw)
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise _fail(row, column, "not an integer", raw) from exc


def optional_int(row: Row, column: str) -> int | None:
    raw = row.values.get(column, "").strip()
    return field_int(row, column) if raw else None


def field_bool(row: Row, column: str, default: bool | None = None) -> bool:
    raw = row.values.get(column, "").strip().lower()
    if not raw:
        if default is None:
            raise _fail(row, column, "required flag is empty", raw)
        return default
    if raw in _TRUE:
        return True
    if raw in _FALSE:
        return False
    raise _fail(row, column, "not a yes/no value", raw)


def field_date(row: Row, column: str, default: date | None = None) -> date:
    raw = row.values.get(column, "").strip()
    if not raw:
        if default is None:
            raise _fail(row, column, "required date is empty", raw)
        return default
    try:
        return parse_date(raw)
    except DataError as exc:
        raise _fail(row, column, "not a date", raw) from exc


def optional_date(row: Row, column: str) -> date | None:
    raw = row.values.get(column, "").strip()
    return field_date(row, column) if raw else None


def field_instant(row: Row, column: str) -> datetime:
    raw = row.values.get(column, "").strip()
    if not raw:
        raise _fail(row, column, "required timestamp is empty", raw)
    try:
        return parse_instant(raw)
    except DataError as exc:
        raise _fail(row, column, "not a timestamp", raw) from exc


def field_enum(row: Row, column: str, parser: Callable[[str], T], default: T | None = None) -> T:
    raw = row.values.get(column, "").strip()
    if not raw:
        if default is None:
            raise _fail(row, column, "required value is empty", raw)
        return default
    try:
        return parser(raw)
    except DataError as exc:
        raise _fail(row, column, str(exc), raw) from exc
