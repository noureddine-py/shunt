"""Machine-readable documents.

The text reports are for people; these are for programs that consume the
engine's output.  Two rules make them safe to compare and to parse:

* **Keys are sorted**, so two runs over the same inputs produce the same
  bytes and a diff between them shows only what changed.
* **Every figure is a string** in plain notation (``"0.138500"``, never
  ``1.385E-1``).  Most JSON parsers read a number as a binary float, which is
  exactly the rounding the engine is written to avoid; a string survives any
  parser and converts straight back to :class:`~decimal.Decimal`.  Counts
  and sequence numbers, which are exact, stay integers.

A value the renderer does not know how to write is an error rather than a
``str()`` guess, and a ``float`` is refused outright, because one reaching a
document means a figure escaped the Decimal discipline somewhere upstream.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from shunt.core.diagnostics import Diagnostic, DiagnosticLog, Severity
from shunt.core.errors import ShuntError
from shunt.core.money import Money, Rate
from shunt.core.timeutil import format_instant
from shunt.core.units import Quantity
from shunt.engine.billing.invoice import Invoice
from shunt.engine.billing.period import BillingPeriod
from shunt.engine.settlement.statement import SettlementStatement

__all__ = [
    "render_json",
    "money_document",
    "quantity_document",
    "diagnostics_document",
    "error_document",
    "invoice_document",
    "statement_document",
]


def render_json(document: Mapping[str, Any]) -> str:
    """Serialise a document with sorted keys and string figures."""

    return json.dumps(_plain(document), sort_keys=True, indent=2, ensure_ascii=False)


def _number(value: Decimal) -> str:
    return format(value, "f")


def _plain(value: Any) -> Any:
    if value is None or isinstance(value, bool | str):
        return value
    if isinstance(value, float):
        raise ShuntError("a float reached a JSON document", value=repr(value))
    if isinstance(value, int):
        return value
    if isinstance(value, Decimal):
        return _number(value)
    if isinstance(value, datetime):
        return format_instant(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(item) for item in value]
    if isinstance(value, Enum):
        return str(getattr(value, "label", value.name.lower()))
    raise ShuntError("no JSON rendering for this value", type=type(value).__name__)


def money_document(money: Money) -> dict[str, Any]:
    return {"amount": money.amount, "currency": money.currency}


def quantity_document(quantity: Quantity) -> dict[str, Any]:
    return {"unit": quantity.unit.symbol, "value": quantity.value}


def _rate_document(rate: Rate) -> dict[str, Any]:
    return {"currency": rate.currency, "per": rate.per.symbol, "value": rate.quantized().value}


def _period_document(period: BillingPeriod) -> dict[str, Any]:
    return {"start_on": period.start_on, "end_on": period.end_on, "days": period.days}


def _diagnostic_document(diagnostic: Diagnostic) -> dict[str, Any]:
    return {
        "code": diagnostic.code,
        "severity": diagnostic.severity.label,
        "message": diagnostic.message,
        "context": {key: _context_value(value) for key, value in diagnostic.context.items()},
    }


def _context_value(value: Any) -> Any:
    """Diagnostic context is free-form; keep what JSON can hold, describe the rest."""

    if isinstance(value, list | tuple):
        return [_context_value(item) for item in value]
    if value is None or isinstance(value, bool | int | str | Decimal | date):
        return value
    return str(value)


def error_document(error: ShuntError) -> dict[str, Any]:
    """An engine error with its context, for a command that reports one as its result."""

    return {
        "error": type(error).__name__,
        "message": error.message,
        "context": {key: _context_value(value) for key, value in error.context.items()},
    }


def diagnostics_document(
    diagnostics: Iterable[Diagnostic] | DiagnosticLog,
    minimum: Severity = Severity.INFO,
) -> dict[str, Any]:
    """Diagnostics at or above ``minimum``, worst first, with counts by severity."""

    entries = [entry for entry in diagnostics if minimum <= entry.severity]
    entries.sort(key=lambda entry: -entry.severity.rank)
    counts = {severity.label: sum(1 for entry in entries if entry.severity is severity) for severity in Severity}
    return {
        "counts": counts,
        "diagnostics": [_diagnostic_document(entry) for entry in entries],
        "has_errors": counts[Severity.ERROR.label] > 0,
    }


def invoice_document(invoice: Invoice) -> dict[str, Any]:
    """Everything the printed invoice shows, and the fingerprint of its figures."""

    return {
        "account_id": invoice.account_id,
        "agreement_id": invoice.agreement_id or None,
        "currency": invoice.currency,
        "due_on": invoice.due_on,
        "energy": quantity_document(invoice.energy),
        "estimated": invoice.is_estimated,
        "fingerprint": invoice.fingerprint(),
        "invoice_id": invoice.invoice_id,
        "issued_on": invoice.issued_on,
        "lines": [
            {
                "amount": money_document(line.amount),
                "code": line.code,
                "description": line.description,
                "detail": [note for note in line.detail if note],
                "kind": line.kind.label,
                "period": line.period,
                "quality": line.quality.label,
                "quantity": quantity_document(line.quantity) if line.quantity is not None else None,
                "rate": _rate_document(line.rate) if line.rate is not None else None,
                "sequence": line.sequence,
                "signed_amount": money_document(line.signed_amount),
            }
            for line in invoice.lines
        ],
        "net_total": money_document(invoice.net_total),
        "notes": list(invoice.notes),
        "period": _period_document(invoice.period),
        "quality": invoice.quality.label,
        "site_id": invoice.site_id or None,
        "tariff_code": invoice.tariff_code or None,
        "tax_total": money_document(invoice.tax_total),
        "total": money_document(invoice.total),
    }


def statement_document(statement: SettlementStatement) -> dict[str, Any]:
    """The reconciliation, the allocation and the data gaps of one statement."""

    reconciliation = statement.reconciliation
    allocation = statement.allocation
    return {
        "allocation": {
            "basis": allocation.basis.label,
            "residual": quantity_document(allocation.residual),
            "shares": [
                {
                    "allocated": quantity_document(share.allocated),
                    "metered": quantity_document(share.metered),
                    "profiled": share.profiled,
                    "settled": quantity_document(share.settled),
                    "site_id": share.site_id,
                }
                for share in allocation.shares
            ],
            "unallocated": quantity_document(allocation.unallocated),
        },
        "data_gaps": [{"reason": reason, "site_id": site_id} for site_id, reason in statement.data_gaps],
        "feeder_id": statement.feeder_id,
        "fingerprint": statement.fingerprint(),
        "generated_on": statement.generated_on,
        "notes": list(statement.notes),
        "period": {"start_on": statement.start_on, "end_on": statement.end_on, "days": statement.days},
        "publishable": statement.is_publishable,
        "reconciliation": {
            "accounted": quantity_document(reconciliation.accounted),
            "delivered": quantity_document(reconciliation.delivered),
            "losses": quantity_document(reconciliation.losses),
            "residual": quantity_document(reconciliation.residual),
            "residual_share": reconciliation.residual_share,
            "tolerance": reconciliation.tolerance,
            "within_tolerance": reconciliation.within_tolerance,
        },
        "statement_id": statement.statement_id,
        "version": statement.version,
    }
