"""Reports: plain-text rendering of everything the engine produces."""

from .invoice import render_invoice, render_invoice_list, render_invoice_summary
from .jsondoc import diagnostics_document, invoice_document, render_json, statement_document
from .quality import render_diagnostics, render_gap_table, render_quality, render_vee
from .settlement import render_allocation, render_statement, render_statement_summary
from .table import Column, Table, format_decimal, key_values, render_table

__all__ = [
    "Column",
    "Table",
    "diagnostics_document",
    "format_decimal",
    "invoice_document",
    "key_values",
    "render_allocation",
    "render_diagnostics",
    "render_gap_table",
    "render_invoice",
    "render_invoice_list",
    "render_invoice_summary",
    "render_json",
    "render_quality",
    "render_statement",
    "render_statement_summary",
    "render_table",
    "render_vee",
    "statement_document",
]
