"""Rendering an invoice as text."""

from __future__ import annotations

from shunt.domain.enums import ChargeKind
from shunt.domain.quality import Quality, worst
from shunt.engine.billing.invoice import Invoice

from .table import Column, Table, key_values

__all__ = ["render_invoice", "render_invoice_summary", "render_invoice_list"]


def render_invoice(invoice: Invoice, show_detail: bool = True) -> str:
    """The full document: header, lines, totals and any notes."""

    header = key_values(
        [
            ("Invoice", invoice.invoice_id),
            ("Account", invoice.account_id),
            ("Site", invoice.site_id or "-"),
            ("Tariff", invoice.tariff_code or "-"),
            ("Period", f"{invoice.period.label} ({invoice.days} days)"),
            ("Issued", invoice.issued_on.isoformat() if invoice.issued_on else "-"),
            ("Due", invoice.due_on.isoformat() if invoice.due_on else "-"),
        ]
    )

    table = Table(
        (
            Column("#", "right", minimum=3),
            Column("code"),
            Column("description"),
            Column("quantity", "right"),
            Column("rate", "right"),
            Column("amount", "right"),
        )
    )
    for line in invoice.lines:
        table.add(
            line.sequence,
            line.code,
            line.description,
            line.quantity.format() if line.quantity is not None else "",
            line.rate.format() if line.rate is not None else "",
            line.amount.format(),
        )
        if show_detail:
            for note in line.detail:
                if note:
                    table.add("", "", f"  {note}", "", "", "")

    totals = key_values(
        [
            ("Net", invoice.net_total.format()),
            ("Tax", invoice.tax_total.format()),
            ("Total", invoice.total.format()),
            ("Energy", invoice.energy.format()),
        ]
    )

    parts = [header, "", table.render(), "", totals]
    if invoice.is_estimated:
        parts.append("")
        parts.append("This bill contains data that was not measured.")
    if invoice.notes:
        parts.append("")
        parts.extend(f"note: {note}" for note in invoice.notes)
    return "\n".join(parts)


def render_invoice_summary(invoice: Invoice) -> str:
    """One line per invoice, for a run listing."""

    marker = "E" if invoice.is_estimated else " "
    return (
        f"{marker} {invoice.invoice_id:<28} {invoice.account_id:<12} "
        f"{invoice.period.label:<24} {invoice.total.format():>14}"
    )


def data_quality(invoice: Invoice) -> Quality:
    """The worst quality of anything on the invoice.

    ``Invoice.quality`` is the quality of its determinants, but a line can be
    worse on its own (an estimated demand on a measured energy bill), and the
    run listing should say so either way.
    """

    return worst([invoice.quality, *(line.quality for line in invoice.lines)])


def render_invoice_list(invoices, title: str = "invoices") -> str:
    """A table of invoices with a total row.

    The ``data`` column names the worst quality behind any invoice that was
    not billed entirely on measured data, and the footer counts them, so a
    run in which half the bills are estimated, or billed on missing data at
    zero kilowatt-hours, does not read like any other run.
    """

    table = Table(
        (
            Column("invoice"),
            Column("account"),
            Column("period"),
            Column("energy", "right"),
            Column("total", "right"),
            Column("data"),
        ),
        title=title,
    )
    items = list(invoices)
    for invoice in items:
        table.add(
            invoice.invoice_id,
            invoice.account_id,
            invoice.period.label,
            invoice.energy.format(1),
            invoice.total.format(),
            data_quality(invoice).label if invoice.is_estimated else "",
        )
    if not items:
        return f"{title}\n(none)"
    from shunt.engine.billing.invoice import combined_total

    total = combined_total(items, items[0].currency)
    estimated = sum(1 for invoice in items if invoice.is_estimated)
    count = f"{len(items)} invoices" + (f" ({estimated} not fully measured)" if estimated else "")
    return table.render() + f"\n\n{count}, {total.format()}"


def charge_breakdown(invoice: Invoice) -> str:
    """Totals by kind of charge, which is what a regulator asks for."""

    table = Table((Column("kind"), Column("lines", "right"), Column("amount", "right")))
    for kind in ChargeKind:
        lines = invoice.lines_of(kind)
        if not lines:
            continue
        total = lines[0].amount.__class__.zero(invoice.currency)
        for line in lines:
            total = total + line.signed_amount
        table.add(kind.label, len(lines), total.format())
    return table.render()
