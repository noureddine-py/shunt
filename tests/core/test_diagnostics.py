"""Diagnostics: what is wrong with the data, collected rather than raised."""


import pytest

from shunt.core.diagnostics import Diagnostic, DiagnosticLog, Severity
from shunt.core.errors import ValidationError


class TestDiagnostics:
    def test_severity_orders_and_parses(self):
        assert Severity.INFO < Severity.ERROR
        assert Severity.parse("Warning") is Severity.WARNING
        with pytest.raises(ValidationError):
            Severity.parse("panic")

    def test_log_collects_and_counts(self):
        log = DiagnosticLog()
        log.info("a", "first")
        log.warning("b", "second", site_id="S-1")
        log.error("c", "third")
        assert log.counts() == {"info": 1, "warning": 1, "error": 1}
        assert log.has_errors and log.worst is Severity.ERROR
        assert log.by_code()["b"] == 1

    def test_context_drops_none_values(self):
        log = DiagnosticLog()
        entry = log.warning("b", "second", site_id="S-1", meter_id=None)
        assert entry.context == {"site_id": "S-1"}

    def test_raise_if_errors_reports_the_first(self):
        log = DiagnosticLog()
        log.error("c", "the bad thing")
        with pytest.raises(ValidationError) as info:
            log.raise_if_errors()
        assert "the bad thing" in str(info.value)

    def test_at_least_filters_by_severity(self):
        log = DiagnosticLog([Diagnostic("a", Severity.INFO, "x"), Diagnostic("b", Severity.ERROR, "y")])
        assert len(log.at_least(Severity.WARNING)) == 1

    def test_render_puts_one_entry_on_each_line(self):
        log = DiagnosticLog()
        log.info("a", "first")
        log.info("b", "second")
        assert len(log.render().splitlines()) == 2
