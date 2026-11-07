"""Deterministic fingerprints.

Two runs of the engine over the same inputs must produce the same invoice, and
a settlement statement records the fingerprint of the data it was computed
from.  Python's built-in ``hash`` is salted per process, so everything that
needs to be stable goes through :func:`fingerprint`.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

__all__ = ["canonical", "fingerprint", "short_fingerprint", "combine"]


def canonical(value: Any) -> str:
    """Render ``value`` in a form that only depends on what it means."""

    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Enum):
        return f"enum:{type(value).__name__}.{value.name}"
    if isinstance(value, Decimal):
        return f"num:{value.normalize():f}"
    if isinstance(value, int | float):
        return f"num:{Decimal(str(value)).normalize():f}"
    if isinstance(value, datetime):
        return f"ts:{value.isoformat()}"
    if isinstance(value, date):
        return f"date:{value.isoformat()}"
    if isinstance(value, str):
        return f"str:{value}"
    if isinstance(value, Mapping):
        body = ",".join(f"{canonical(k)}={canonical(v)}" for k, v in sorted(value.items(), key=lambda kv: canonical(kv[0])))
        return "{" + body + "}"
    if isinstance(value, list | tuple) or (isinstance(value, Sequence) and not isinstance(value, str | bytes)):
        return "[" + ",".join(canonical(item) for item in value) + "]"
    if isinstance(value, set | frozenset):
        return "<" + ",".join(sorted(canonical(item) for item in value)) + ">"
    if hasattr(value, "fingerprint_parts"):
        return canonical(value.fingerprint_parts())
    if hasattr(value, "__dataclass_fields__"):
        fields = {name: getattr(value, name) for name in value.__dataclass_fields__}
        return f"{type(value).__name__}{canonical(fields)}"
    return f"repr:{value!r}"


def fingerprint(*values: Any) -> str:
    """A stable 64-character digest of the values given."""

    digest = hashlib.sha256()
    for value in values:
        digest.update(canonical(value).encode("utf-8"))
        digest.update(b"\x1e")
    return digest.hexdigest()


def short_fingerprint(*values: Any, length: int = 12) -> str:
    return fingerprint(*values)[:length]


def combine(digests: Iterable[str]) -> str:
    """Fold several fingerprints into one, order-independently."""

    digest = hashlib.sha256()
    for item in sorted(digests):
        digest.update(item.encode("ascii"))
    return digest.hexdigest()
