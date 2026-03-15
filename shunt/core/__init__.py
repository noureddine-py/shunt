"""Building blocks shared by every layer above: ids, diagnostics, storage, io."""

from .diagnostics import Diagnostic, DiagnosticLog, Severity
from .hashing import canonical, fingerprint, short_fingerprint
from .identity import ChannelKey, Identifier, normalise_id
from .registry import Registry
from .textio import Row, encode_row, read_records, write_delimited

__all__ = [
    "ChannelKey",
    "Diagnostic",
    "DiagnosticLog",
    "Identifier",
    "Registry",
    "Row",
    "Severity",
    "canonical",
    "encode_row",
    "fingerprint",
    "normalise_id",
    "read_records",
    "short_fingerprint",
    "write_delimited",
]
