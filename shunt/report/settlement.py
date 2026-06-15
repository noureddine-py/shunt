"""Rendering settlement statements."""

from __future__ import annotations

from ..settlement.statement import SettlementStatement
from .table import Column, Table, key_values

__all__ = ["render_statement", "render_allocation", "render_statement_summary"]


def render_statement(statement: SettlementStatement) -> str:
    """The full statement: header, reconciliation and per-site allocation."""

    reconciliation = statement.reconciliation
    header = key_values(
        [
            ("Statement", f"{statement.statement_id} v{statement.version}"),
            ("Feeder", statement.feeder_id),
            ("Period", f"{statement.start_on.isoformat()}..{statement.end_on.isoformat()} ({statement.days} days)"),
            ("Delivered", reconciliation.delivered.format()),
            ("Accounted", reconciliation.accounted.format()),
            ("Losses", reconciliation.losses.format()),
            ("Residual", f"{reconciliation.residual.format()} ({reconciliation.residual_share:.4%})"),
            ("Tolerance", f"{reconciliation.tolerance:.4%}"),
            ("Publishable", "yes" if statement.is_publishable else "no"),
            ("Fingerprint", statement.fingerprint()),
        ]
    )
    return "\n".join([header, "", render_allocation(statement)])


def render_allocation(statement: SettlementStatement) -> str:
    """Per-site metered, allocated and settled energy."""

    table = Table(
        (
            Column("site"),
            Column("metered", "right"),
            Column("allocated", "right"),
            Column("settled", "right"),
            Column("profiled"),
        ),
        title=f"allocation ({statement.allocation.basis.label})",
    )
    for share in statement.allocation.shares:
        table.add(
            share.site_id,
            share.metered.format(1),
            share.allocated.format(3),
            share.settled.format(1),
            "yes" if share.profiled else "",
        )
    return table.render()


def render_statement_summary(statement: SettlementStatement) -> str:
    """One line, for a list of statements."""

    marker = " " if statement.is_publishable else "!"
    return (
        f"{marker} {statement.statement_id:<24} {statement.feeder_id:<10} "
        f"{statement.delivered.format(1):>16} residual {statement.residual.format(1):>14}"
    )
