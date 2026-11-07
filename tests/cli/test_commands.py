"""The command line."""

import io
import json
from datetime import date
from decimal import Decimal

import pytest

from shunt.cli.args import COMMANDS, build_parser, command_names, describe_commands
from shunt.cli.context import build_context, resolve_period
from shunt.cli.main import run
from shunt.core.errors import CliError
from tests.builders import SAMPLE_DIR


def invoke(*argv):
    stream = io.StringIO()
    code = run(["--data", str(SAMPLE_DIR), *argv], stream)
    return code, stream.getvalue()


class TestArguments:
    def test_every_command_has_a_handler_and_a_summary(self):
        for spec in COMMANDS:
            assert ":" in spec.handler
            assert spec.summary

    def test_command_names_are_unique(self):
        names = command_names()
        assert len(set(names)) == len(names)

    def test_the_parser_records_the_spec(self):
        args = build_parser().parse_args(["--data", "x", "bill", "--month", "2026-01"])
        assert args.spec.handler == "commands_bill:bill"
        assert args.month == "2026-01"

    def test_verbose_is_accepted_before_or_after_the_command(self):
        parser = build_parser()
        assert parser.parse_args(["-v", "describe"]).verbose
        assert parser.parse_args(["describe", "-v"]).verbose
        assert not parser.parse_args(["describe"]).verbose

    def test_describe_commands_lists_them_all(self):
        assert len(describe_commands().splitlines()) == len(COMMANDS)


class TestPeriodResolution:
    def test_a_month_becomes_a_half_open_range(self):
        assert resolve_period(None, None, "2026-02") == (date(2026, 2, 1), date(2026, 3, 1))
        assert resolve_period(None, None, "2026-12") == (date(2026, 12, 1), date(2027, 1, 1))

    def test_explicit_dates_are_used_as_given(self):
        assert resolve_period("2026-01-05", "2026-01-09", None) == (date(2026, 1, 5), date(2026, 1, 9))

    def test_a_period_is_required(self):
        with pytest.raises(CliError):
            resolve_period(None, None, None)

    def test_month_and_dates_are_mutually_exclusive(self):
        with pytest.raises(CliError):
            resolve_period("2026-01-01", "2026-02-01", "2026-01")

    def test_a_malformed_month_is_rejected(self):
        with pytest.raises(CliError):
            resolve_period(None, None, "January")
        with pytest.raises(CliError):
            resolve_period(None, None, "2026-13")

    @pytest.mark.parametrize("month", ["0000-01", "9999-12", "10000-01"])
    def test_a_month_outside_the_calendar_is_a_cli_error(self, month):
        with pytest.raises(CliError):
            resolve_period(None, None, month)

    def test_a_backwards_range_is_rejected(self):
        with pytest.raises(CliError):
            resolve_period("2026-02-01", "2026-01-01", None)


class TestCommands:
    def test_no_command_prints_usage(self):
        stream = io.StringIO()
        assert run([], stream) == 2
        assert "commands:" in stream.getvalue()

    def test_describe_summarises_the_feed(self):
        code, text = invoke("describe")
        assert code == 0
        assert "Sites" in text and "Interval records" in text

    def test_describe_lists_the_feed_files_when_verbose(self):
        _, text = invoke("-v", "describe")
        assert "sites.csv" in text

    def test_validate_is_quiet_on_a_clean_feed(self):
        code, text = invoke("validate")
        assert code == 0
        assert "no diagnostics" in text or "diagnostics" in text

    def test_channels_reports_coverage(self):
        code, text = invoke("channels", "--from", "2026-01-01", "--to", "2026-01-08")
        assert code == 0
        assert "M-1001:1" in text and "coverage" in text

    def test_channels_can_be_limited_to_a_site(self):
        _, text = invoke("channels", "--site", "S-1001", "--from", "2026-01-01", "--to", "2026-01-08")
        assert "M-1001:1" in text and "M-2001:1" not in text

    def test_vee_shows_the_pipeline_for_one_channel(self):
        code, text = invoke("vee", "M-1002:1", "--from", "2026-01-01", "--to", "2026-01-08")
        assert code == 0
        assert "validation" in text and "estimation" in text

    def test_vee_runs_the_rules_billing_runs_for_that_channel(self):
        # M-3001:2 is a solar export channel: its midday output is many times
        # its daily mean, and the spike rule is not applied to export.
        code, text = invoke("vee", "M-3001:2", "--from", "2026-01-01", "--to", "2026-01-16")
        assert code == 0
        assert "vee.spike" not in text
        assert "Changed  : 0" in text

    def test_vee_rejects_a_malformed_channel(self):
        code, text = invoke("vee", "M-1002", "--from", "2026-01-01", "--to", "2026-01-08")
        assert code == 2 and "meter:channel" in text

    def test_bill_lists_every_invoice(self):
        code, text = invoke("bill", "--from", "2026-01-01", "--to", "2026-01-16")
        assert code == 0
        assert text.count("INV-") == 5
        assert "5 invoices" in text

    def test_bill_says_which_invoices_rest_on_estimates(self):
        _, text = invoke("bill", "--from", "2026-01-01", "--to", "2026-01-16")
        estimated = [line.split()[0] for line in text.splitlines() if line.rstrip().endswith("estimated")]
        assert estimated == ["INV-A-1002-20260101-002", "INV-A-4001-20260101-005"]
        assert "5 invoices (2 not fully measured)" in text

    def test_bill_can_print_each_invoice_in_full(self):
        _, text = invoke("bill", "--detail", "--from", "2026-01-01", "--to", "2026-01-08")
        assert "Account" in text and "Due" in text

    def test_invoice_prints_one_document(self):
        code, text = invoke("invoice", "AG-3001", "--from", "2026-01-01", "--to", "2026-01-16")
        assert code == 0
        assert "IND-TOU" in text and "Billing demand" in text

    def test_an_unknown_agreement_is_reported(self):
        code, text = invoke("invoice", "AG-9999", "--from", "2026-01-01", "--to", "2026-01-08")
        assert code == 2 and "no such agreement" in text

    def test_determinants_lists_the_quantities(self):
        code, text = invoke("determinants", "AG-1002", "--from", "2026-01-01", "--to", "2026-01-08")
        assert code == 0
        assert "determinants" in text and "PEAK" in text

    def test_settle_reconciles_a_feeder(self):
        code, text = invoke(
            "settle", "F-01", "--delivered", "1600", "--from", "2026-01-01", "--to", "2026-01-16"
        )
        assert "Residual" in text
        assert code in (0, 1)

    def test_settle_with_nothing_delivered_is_not_publishable(self):
        code, text = invoke(
            "settle", "F-01", "--delivered", "0", "--from", "2026-01-01", "--to", "2026-01-16"
        )
        assert code == 1
        assert "Publishable: no" in text and "undefined" in text

    def test_settle_will_not_publish_over_days_with_no_data(self):
        # The sample has data for 1-15 January only; the residual over the
        # month is inside tolerance, but half of every site's month is missing.
        code, text = invoke(
            "settle", "F-01", "--delivered", "1593", "--from", "2026-01-01", "--to", "2026-01-31"
        )
        assert code == 1
        assert "incomplete data" in text and "360 of 720 intervals missing" in text

    def test_settle_names_a_site_it_could_not_account_for(self):
        code, text = invoke(
            "settle", "F-02", "--delivered", "21000", "--from", "2026-01-01", "--to", "2026-01-16"
        )
        assert code == 1
        assert "S-4001" in text and "no interval data" in text

    def test_settle_rejects_an_unknown_feeder(self):
        code, text = invoke("settle", "F-99", "--delivered", "10", "--month", "2026-01")
        assert code == 2 and "no sites" in text

    def test_shape_prints_an_average_day(self):
        code, text = invoke("shape", "S-3001", "--from", "2026-01-01", "--to", "2026-01-16")
        assert code == 0
        assert "average day" in text and "Load factor" in text

    def test_anomalies_reports_on_a_site(self):
        code, text = invoke("anomalies", "S-1001", "--from", "2026-01-01", "--to", "2026-01-16")
        assert code == 0
        assert "days" in text

    def test_anomalies_over_a_period_with_no_data_says_it_could_not_judge(self):
        code, text = invoke("anomalies", "S-1001", "--month", "2026-03")
        assert code == 1
        assert "0 whole days" in text and "nothing above" not in text

    def test_benchmark_ranks_the_sites(self):
        code, text = invoke("benchmark", "--from", "2026-01-01", "--to", "2026-01-16")
        assert code == 0
        assert "benchmark by daily" in text and "S-2001" in text

    def test_an_undecodable_feed_file_is_one_line_naming_it(self, tmp_path):
        for source in SAMPLE_DIR.iterdir():
            (tmp_path / source.name).write_bytes(source.read_bytes())
        (tmp_path / "sites.csv").write_bytes(b"site_id,name\nS-1001,Caf\xe9\n")
        stream = io.StringIO()
        code = run(["--data", str(tmp_path), "describe"], stream)
        assert code == 2
        assert "file=sites.csv" in stream.getvalue() and "line=2" in stream.getvalue()
        assert run(["--data", str(tmp_path), "--encoding", "latin-1", "describe"], io.StringIO()) == 0

    def test_benchmark_leaves_out_lone_percentiles_and_empty_sites(self):
        code, text = invoke("benchmark", "--from", "2026-01-01", "--to", "2026-01-16")
        assert code == 0
        row = next(line for line in text.splitlines() if line.startswith("S-3001"))
        assert row.split()[-2:] == ["1/1", "-"]

    def test_benchmark_over_a_period_with_no_data_says_so(self):
        code, text = invoke("benchmark", "--month", "2026-03")
        assert code == 1 and "no site has usable interval data" in text

    def test_an_impossible_month_is_one_line_on_the_error_stream(self):
        out, err = io.StringIO(), io.StringIO()
        code = run(["--data", str(SAMPLE_DIR), "bill", "--month", "0000-01"], out, err)
        assert code == 2
        assert out.getvalue() == ""
        assert err.getvalue().startswith("error: month out of range") and "Traceback" not in err.getvalue()

    def test_errors_and_results_go_to_separate_streams(self):
        out, err = io.StringIO(), io.StringIO()
        code = run(["--data", str(SAMPLE_DIR), "invoice", "AG-9999", "--month", "2026-01"], out, err)
        assert code == 2
        assert out.getvalue() == "" and "no such agreement" in err.getvalue()

    def test_describe_can_write_json(self):
        code, text = invoke("--format", "json", "describe")
        document = json.loads(text)
        assert code == 0
        assert document["feed"]["sites"] == 5 and document["configuration"]["zone"] == "UTC"

    def test_validate_writes_the_diagnostics_as_json(self):
        code, text = invoke("--format", "json", "validate")
        assert code == 0 and json.loads(text)["has_errors"] is False

    def test_bill_json_totals_reconcile_with_its_invoices(self):
        code, text = invoke("--format", "json", "bill", "--from", "2026-01-01", "--to", "2026-01-16")
        document = json.loads(text)
        assert code == 0 and len(document["invoices"]) == 5
        total = sum(Decimal(item["total"]["amount"]) for item in document["invoices"])
        assert total == Decimal(document["total"]["amount"])

    def test_json_output_is_byte_for_byte_repeatable(self):
        argv = ("--format", "json", "bill", "--from", "2026-01-01", "--to", "2026-01-16")
        assert invoke(*argv)[1] == invoke(*argv)[1]

    def test_invoice_and_settle_write_json(self):
        code, text = invoke(
            "--format", "json", "invoice", "AG-3001", "--from", "2026-01-01", "--to", "2026-01-16"
        )
        assert code == 0 and json.loads(text)["tariff_code"] == "IND-TOU"
        code, text = invoke(
            "--format", "json", "settle", "F-01", "--delivered", "1593",
            "--from", "2026-01-01", "--to", "2026-01-31",
        )
        document = json.loads(text)
        assert code == 1 and document["publishable"] is False and len(document["data_gaps"]) == 3

    def test_json_is_refused_for_a_command_without_it(self):
        out, err = io.StringIO(), io.StringIO()
        argv = ["--data", str(SAMPLE_DIR), "--format", "json", "shape", "S-1001", "--month", "2026-01"]
        code = run(argv, out, err)
        assert code == 2 and out.getvalue() == "" and "no JSON output" in err.getvalue()

    def test_a_missing_data_directory_is_an_error(self):
        stream = io.StringIO()
        code = run(["--data", "/nowhere/at/all", "describe"], stream)
        assert code == 2 and "error:" in stream.getvalue()


class TestContext:
    def test_the_context_carries_the_configuration(self):
        context = build_context(str(SAMPLE_DIR), zone="NA_EASTERN", currency="usd", resolution=60)
        assert context.config.zone.name == "NA_EASTERN"
        assert context.config.currency == "USD"
        assert context.config.resolution_minutes == 60
        assert "sites" in context.describe()

    def test_billing_and_the_vee_command_estimate_in_the_configured_zone(self):
        context = build_context(str(SAMPLE_DIR), zone="NA_EASTERN")
        key = context.reference.meters.require("M-1001").channels[0].key
        assert context.billing_options().vee.estimation.zone.name == "NA_EASTERN"
        assert context.vee_settings(key).estimation == context.billing_options().vee.estimation

    def test_site_series_sums_the_import_channels(self):
        context = build_context(str(SAMPLE_DIR))
        built = context.site_series("S-3001", date(2026, 1, 1), date(2026, 1, 3))
        assert built.count == 48

    def test_a_site_without_interval_channels_is_an_error(self):
        context = build_context(str(SAMPLE_DIR))
        with pytest.raises(CliError):
            context.site_series("S-4001", date(2026, 1, 1), date(2026, 1, 3))
