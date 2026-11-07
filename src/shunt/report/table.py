"""A small fixed-width table renderer.

Reports are plain text on purpose: they go into terminals, log files and email
bodies, and every one of those places is happier with columns that line up
than with a format that needs a viewer.  Numbers align right, text aligns
left, and a column that would overflow is truncated with an ellipsis rather
than being allowed to break the grid.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from shunt.core.errors import ShuntError

__all__ = ["Column", "Table", "render_table", "format_decimal", "rule"]


def format_decimal(value: object, places: int = 2, thousands: bool = True) -> str:
    """Render a number with a fixed number of decimal places."""

    if value is None:
        return ""
    if not isinstance(value, Decimal):
        value = Decimal(str(value))
    quantised = value.quantize(Decimal(1).scaleb(-places)) if places >= 0 else value
    if thousands:
        return f"{quantised:,.{max(places, 0)}f}"
    return f"{quantised:.{max(places, 0)}f}"


def rule(width: int, character: str = "-") -> str:
    return character * max(width, 0)


@dataclass(frozen=True, slots=True)
class Column:
    """One column: a heading, an alignment and an optional fixed width."""

    heading: str
    align: str = "left"
    width: int | None = None
    minimum: int = 0

    def __post_init__(self) -> None:
        if self.align not in ("left", "right", "centre"):
            raise ShuntError("unknown column alignment", align=self.align)

    def pad(self, text: str, width: int) -> str:
        if len(text) > width:
            return text[: max(width - 1, 0)] + "…" if width > 1 else text[:width]
        if self.align == "right":
            return text.rjust(width)
        if self.align == "centre":
            return text.center(width)
        return text.ljust(width)


@dataclass(slots=True)
class Table:
    """Columns and rows, rendered on demand."""

    columns: tuple[Column, ...]
    rows: list[tuple[str, ...]] = field(default_factory=list)
    title: str = ""
    gap: str = "  "

    def add(self, *values: object) -> Table:
        if len(values) != len(self.columns):
            raise ShuntError(
                "row does not match the column count",
                expected=len(self.columns),
                found=len(values),
            )
        self.rows.append(tuple("" if value is None else str(value) for value in values))
        return self

    def extend(self, rows: Iterable[Sequence[object]]) -> Table:
        for row in rows:
            self.add(*row)
        return self

    @property
    def is_empty(self) -> bool:
        return not self.rows

    def widths(self) -> tuple[int, ...]:
        widths = []
        for index, column in enumerate(self.columns):
            if column.width is not None:
                widths.append(column.width)
                continue
            longest = max(
                [len(column.heading)] + [len(row[index]) for row in self.rows],
                default=len(column.heading),
            )
            widths.append(max(longest, column.minimum))
        return tuple(widths)

    def render(self, header: bool = True) -> str:
        widths = self.widths()
        lines: list[str] = []
        if self.title:
            lines.append(self.title)
            lines.append(rule(len(self.title), "="))
        if header:
            lines.append(self.gap.join(column.pad(column.heading, width) for column, width in zip(self.columns, widths)))
            lines.append(self.gap.join(rule(width) for width in widths))
        for row in self.rows:
            lines.append(
                self.gap.join(column.pad(value, width) for column, value, width in zip(self.columns, row, widths))
            )
        return "\n".join(lines)

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.render()


def render_table(
    headings: Sequence[str],
    rows: Iterable[Sequence[object]],
    aligns: Sequence[str] = (),
    title: str = "",
) -> str:
    """Render a table in one call."""

    columns = tuple(
        Column(heading, aligns[index] if index < len(aligns) else "left")
        for index, heading in enumerate(headings)
    )
    table = Table(columns, title=title)
    table.extend(rows)
    return table.render()


def key_values(pairs: Sequence[tuple[str, object]], separator: str = ": ") -> str:
    """Render a block of label/value pairs with the labels aligned."""

    if not pairs:
        return ""
    width = max(len(label) for label, _ in pairs)
    return "\n".join(f"{label.ljust(width)}{separator}{value}" for label, value in pairs)
