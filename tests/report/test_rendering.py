"""Text rendering."""

import json
from datetime import date
from decimal import Decimal

import pytest

from shunt.core.diagnostics import DiagnosticLog, Severity
from shunt.core.errors import ShuntError
from shunt.core.money import Money, Rate
from shunt.core.units import Quantity
from shunt.domain.enums import ChargeKind
from shunt.domain.quality import Quality
from shunt.engine.billing.invoice import InvoiceBuilder
from shunt.engine.billing.period import BillingPeriod
from shunt.engine.series.quality import summarise
from shunt.engine.settlement.statement import build_statement
from shunt.engine.tariff.components import RatedCharge
from shunt.engine.vee.edits import Edit
from shunt.engine.vee.pipeline import run_vee
from shunt.report.invoice import (
    charge_breakdown,
    render_invoice,
    render_invoice_list,
    render_invoice_summary,
)
from shunt.report.jsondoc import error_document, invoice_document, render_json, statement_document
from shunt.report.quality import (
    render_coverage_summary,
    render_diagnostics,
    render_gap_table,
    render_quality,
    render_vee,
    worst_channels,
)
from shunt.report.settlement import render_allocation, render_statement, render_statement_summary
from shunt.report.table import Column, Table, format_decimal, key_values, render_table, rule
from tests.builders import channel_key, instant, series

PERIOD = BillingPeriod(date(2026, 1, 1), date(2026, 2, 1))


def invoice():
    builder = InvoiceBuilder("A-1", PERIOD).for_agreement("AG-1", "S-1", "RES")
    builder.add_rated(
        [
            RatedCharge("SC", ChargeKind.FIXED, Money("12.40"), "Service", Quantity("31"), Rate("0.40")),
            RatedCharge(
                "EN",
                ChargeKind.ENERGY,
                Money("50.00"),
                "Energy",
                Quantity("400"),
                Rate("0.125"),
                detail=("first block",),
            ),
        ]
    )
    return builder.build()


class TestTable:
    def test_columns_pad_and_align(self):
        table = Table((Column("left"), Column("right", "right")))
        table.add("a", "1").add("bbbb", "22")
        rendered = table.render()
        lines = rendered.splitlines()
        assert lines[0].startswith("left")
        assert lines[2].endswith(" 1")

    def test_long_values_are_truncated_to_the_column_width(self):
        table = Table((Column("x", width=4),))
        table.add("abcdefgh")
        assert table.render().splitlines()[-1] == "abc…"

    def test_row_width_is_checked(self):
        table = Table((Column("a"), Column("b")))
        with pytest.raises(ShuntError):
            table.add("only one")

    def test_unknown_alignment_is_refused(self):
        with pytest.raises(ShuntError):
            Column("x", "diagonal")

    def test_title_and_rule(self):
        table = Table((Column("a"),), title="things")
        table.add("1")
        assert table.render().splitlines()[1] == "======"
        assert rule(3) == "---"

    def test_render_table_helper(self):
        text = render_table(["a", "b"], [[1, 2]], ["left", "right"], title="t")
        assert "a" in text and "2" in text

    def test_format_decimal_and_key_values(self):
        assert format_decimal(Decimal("1234.567")) == "1,234.57"
        assert format_decimal(None) == ""
        assert key_values([("a", 1), ("bb", 2)]).splitlines()[0] == "a : 1"
        assert key_values([]) == ""

    def test_an_empty_table_reports_itself(self):
        assert Table((Column("a"),)).is_empty


class TestInvoiceReport:
    def test_the_document_carries_header_lines_and_totals(self):
        text = render_invoice(invoice())
        assert "Invoice" in text and "INV-A-1-20260101-001" in text
        assert "Energy" in text and "Total" in text
        assert "first block" in text

    def test_detail_can_be_suppressed(self):
        assert "first block" not in render_invoice(invoice(), show_detail=False)

    def test_estimated_invoices_say_so(self):
        builder = InvoiceBuilder("A-1", PERIOD)
        builder.add_rated([RatedCharge("EN", ChargeKind.ENERGY, Money("1"), quality=Quality.ESTIMATED)])
        assert "not measured" in render_invoice(builder.build())

    def test_summary_and_list(self):
        assert "INV-A-1" in render_invoice_summary(invoice())
        listing = render_invoice_list([invoice()])
        assert "1 invoices" in listing
        assert render_invoice_list([], "nothing") == "nothing\n(none)"

    def test_the_list_marks_invoices_that_were_not_fully_measured(self):
        builder = InvoiceBuilder("A-2", PERIOD)
        builder.add_rated([RatedCharge("EN", ChargeKind.ENERGY, Money("1"), quality=Quality.MISSING)])
        listing = render_invoice_list([invoice(), builder.build()])
        rows = [line for line in listing.splitlines() if line.startswith("INV-")]
        assert rows[0].rstrip().endswith("USD") and rows[1].rstrip().endswith("missing")
        assert "2 invoices (1 not fully measured)" in listing

    def test_breakdown_groups_by_kind(self):
        text = charge_breakdown(invoice())
        assert "energy" in text and "fixed" in text


class TestQualityReport:
    def test_quality_block_lists_the_figures(self):
        text = render_quality(summarise(series([1, 2, 3])))
        assert "Coverage" in text and "100.00%" in text

    def test_gap_table_lists_each_gap(self):
        built = series([1, 2, 3]).replace_at(1, 0, Quality.MISSING)
        assert "1" in render_gap_table(built)
        assert render_gap_table(series([1, 2])).endswith("(none)")

    def test_diagnostics_render_worst_first(self):
        log = DiagnosticLog()
        log.info("a", "note")
        log.error("b", "problem", site_id="S-1")
        text = render_diagnostics(log)
        assert text.splitlines()[4].startswith("error")
        assert render_diagnostics(DiagnosticLog()) == "no diagnostics"
        assert "note" not in render_diagnostics(log, Severity.ERROR)

    def test_vee_report_covers_every_stage(self):
        key = channel_key()
        built = series([1, 0, 3], key=key).replace_at(1, 0, Quality.MISSING)
        text = render_vee(run_vee(built), str(key))
        assert "validation" in text and "estimation" in text and "after" in text

    def test_vee_report_lists_edits_with_what_they_replaced(self):
        key = channel_key()
        built = series([1, 2, 3], key=key)
        edits = [Edit(key, instant(hour=1), 9, "meter fault", "ops"), Edit(key, instant(hour=7), 1)]
        text = render_vee(run_vee(built, edits=edits), str(key))
        assert "edits" in text and "2 actual" in text and "9 edited" in text and "meter fault" in text
        assert "rejected" in text and "outside the series" in text
        assert "edits" not in render_vee(run_vee(built), str(key))

    def test_coverage_summary_and_worst_channels(self):
        good = series([1, 2, 3])
        bad = series([1, 2, 3]).replace_at(0, 0, Quality.MISSING)
        text = render_coverage_summary({"M-1:1": good, "M-2:1": bad})
        assert "coverage" in text
        assert list(worst_channels({"M-1:1": good, "M-2:1": bad}, 1)) == ["M-2:1"]


class TestSettlementReport:
    def _statement(self):
        return build_statement(
            "F-1",
            date(2026, 1, 1),
            date(2026, 2, 1),
            Quantity("1004"),
            {"S-1": Quantity("600"), "S-2": Quantity("400")},
        )

    def test_statement_shows_the_reconciliation_and_allocation(self):
        text = render_statement(self._statement())
        assert "Delivered" in text and "Residual" in text
        assert "allocation (consumption)" in text
        assert "S-1" in text

    def test_statement_lists_the_sites_with_incomplete_data(self):
        statement = build_statement(
            "F-1",
            date(2026, 1, 1),
            date(2026, 2, 1),
            Quantity("1004"),
            {"S-1": Quantity("600"), "S-2": Quantity("400")},
            data_gaps=[("S-3", "no interval data; not accounted for")],
        )
        text = render_statement(statement)
        assert "incomplete data" in text and "S-3" in text and "Publishable: no" in text
        assert "incomplete data" not in render_statement(self._statement())

    def test_allocation_table_marks_profiled_sites(self):
        text = render_allocation(self._statement())
        assert "profiled" in text

    def test_summary_marks_an_unpublishable_statement(self):
        bad = build_statement(
            "F-1", date(2026, 1, 1), date(2026, 2, 1), Quantity("2000"), {"S-1": Quantity("600")}
        )
        assert render_statement_summary(bad).startswith("!")
        assert render_statement_summary(self._statement()).startswith(" ")


class TestJsonDocuments:
    def test_keys_are_sorted_and_figures_are_plain_strings(self):
        text = render_json({"b": Decimal("1E-26"), "a": [Decimal("1E+3"), 2, None, True]})
        assert text.index('"a"') < text.index('"b"')
        assert json.loads(text) == {"a": ["1000", 2, None, True], "b": "0.00000000000000000000000001"}

    def test_a_float_is_refused(self):
        with pytest.raises(ShuntError):
            render_json({"rate": 0.1})

    def test_an_unknown_value_is_refused_rather_than_guessed(self):
        with pytest.raises(ShuntError):
            render_json({"thing": object()})

    def test_an_error_document_keeps_context_json_cannot_hold_as_text(self):
        error = ShuntError("could not rate", agreement_id="AG-1", key=channel_key(), demand=Decimal("1.5"))
        document = json.loads(render_json(error_document(error)))
        assert document["error"] == "ShuntError" and document["message"] == "could not rate"
        assert document["context"] == {"agreement_id": "AG-1", "demand": "1.5", "key": "M-1:1"}

    def test_an_invoice_document_carries_its_lines_and_totals(self):
        built = invoice()
        document = json.loads(render_json(invoice_document(built)))
        assert document["invoice_id"] == built.invoice_id
        assert Decimal(document["total"]["amount"]) == built.total.amount
        assert [line["sequence"] for line in document["lines"]] == [line.sequence for line in built.lines]
        assert document["lines"][1]["rate"] == {"currency": "USD", "per": "kWh", "value": "0.125000"}

    def test_a_statement_document_shares_add_back_to_the_residual(self):
        statement = build_statement(
            "F-1",
            date(2026, 1, 1),
            date(2026, 2, 1),
            Quantity("1003"),
            {"S-1": Quantity("1"), "S-2": Quantity("1"), "S-3": Quantity("998")},
            data_gaps=[("S-3", "no interval data")],
        )
        document = json.loads(render_json(statement_document(statement)))
        shares = document["allocation"]["shares"]
        assert sum(Decimal(share["allocated"]["value"]) for share in shares) == statement.residual.value
        assert document["data_gaps"] == [{"reason": "no interval data", "site_id": "S-3"}]
        assert document["publishable"] is False
