"""Diagnostics: the engine's way of complaining without stopping.

Ingest and validation collect problems rather than raising on the first one,
because an operator wants the whole list of what is wrong with a file, not its
first line.  A :class:`Diagnostic` is a code, a severity, a message and the
context needed to find the record again.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from shunt.errors import ValidationError

__all__ = ["Severity", "Diagnostic", "DiagnosticLog"]


class Severity(Enum):
    """How much a diagnostic matters, ordered from least to most."""

    INFO = ("info", 0)
    WARNING = ("warning", 1)
    ERROR = ("error", 2)

    def __init__(self, label: str, rank: int) -> None:
        self.label = label
        self.rank = rank

    def __lt__(self, other: Severity) -> bool:
        return self.rank < other.rank

    def __le__(self, other: Severity) -> bool:
        return self.rank <= other.rank

    @classmethod
    def parse(cls, text: str) -> Severity:
        wanted = text.strip().lower()
        for member in cls:
            if member.label == wanted:
                return member
        raise ValidationError("unknown severity", value=text)


@dataclass(frozen=True, slots=True)
class Diagnostic:
    """One problem found in the data."""

    code: str
    severity: Severity
    message: str
    context: dict[str, Any] = field(default_factory=dict)

    @property
    def is_error(self) -> bool:
        return self.severity is Severity.ERROR

    @property
    def is_warning(self) -> bool:
        return self.severity is Severity.WARNING

    def render(self) -> str:
        parts = ", ".join(f"{k}={v}" for k, v in sorted(self.context.items()))
        head = f"[{self.severity.label}] {self.code}: {self.message}"
        return f"{head} ({parts})" if parts else head

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity.label,
            "message": self.message,
            "context": dict(self.context),
        }

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.render()


class DiagnosticLog:
    """An ordered, append-only collection of diagnostics."""

    __slots__ = ("_entries",)

    def __init__(self, entries: Iterable[Diagnostic] = ()) -> None:
        self._entries: list[Diagnostic] = list(entries)

    def add(self, diagnostic: Diagnostic) -> Diagnostic:
        self._entries.append(diagnostic)
        return diagnostic

    def record(self, code: str, severity: Severity, message: str, **context: Any) -> Diagnostic:
        cleaned = {k: v for k, v in context.items() if v is not None}
        return self.add(Diagnostic(code, severity, message, cleaned))

    def info(self, code: str, message: str, **context: Any) -> Diagnostic:
        return self.record(code, Severity.INFO, message, **context)

    def warning(self, code: str, message: str, **context: Any) -> Diagnostic:
        return self.record(code, Severity.WARNING, message, **context)

    def error(self, code: str, message: str, **context: Any) -> Diagnostic:
        return self.record(code, Severity.ERROR, message, **context)

    def extend(self, other: DiagnosticLog | Iterable[Diagnostic]) -> DiagnosticLog:
        entries = other.entries if isinstance(other, DiagnosticLog) else other
        self._entries.extend(entries)
        return self

    @property
    def entries(self) -> tuple[Diagnostic, ...]:
        return tuple(self._entries)

    @property
    def errors(self) -> tuple[Diagnostic, ...]:
        return tuple(d for d in self._entries if d.severity is Severity.ERROR)

    @property
    def warnings(self) -> tuple[Diagnostic, ...]:
        return tuple(d for d in self._entries if d.severity is Severity.WARNING)

    @property
    def has_errors(self) -> bool:
        return any(d.severity is Severity.ERROR for d in self._entries)

    @property
    def worst(self) -> Severity | None:
        if not self._entries:
            return None
        return max((d.severity for d in self._entries), key=lambda s: s.rank)

    def by_code(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for entry in self._entries:
            counts[entry.code] = counts.get(entry.code, 0) + 1
        return counts

    def counts(self) -> dict[str, int]:
        return {
            severity.label: sum(1 for d in self._entries if d.severity is severity)
            for severity in Severity
        }

    def filter(self, predicate: Callable[[Diagnostic], bool]) -> DiagnosticLog:
        return DiagnosticLog(d for d in self._entries if predicate(d))

    def at_least(self, severity: Severity) -> DiagnosticLog:
        return self.filter(lambda d: severity <= d.severity)

    def raise_if_errors(self, message: str = "the data did not validate") -> None:
        errors = self.errors
        if errors:
            raise ValidationError(
                message,
                errors=len(errors),
                first=errors[0].render(),
            )

    def render(self) -> str:
        return "\n".join(entry.render() for entry in self._entries)

    def __iter__(self) -> Iterator[Diagnostic]:
        return iter(self._entries)

    def __len__(self) -> int:
        return len(self._entries)

    def __bool__(self) -> bool:
        return bool(self._entries)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        counts = self.counts()
        return f"DiagnosticLog(errors={counts['error']}, warnings={counts['warning']}, info={counts['info']})"
