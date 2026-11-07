"""Reading a feed."""

from datetime import date
from decimal import Decimal

import pytest

from shunt.core.diagnostics import DiagnosticLog
from shunt.core.errors import DataError, IngestError, TariffError
from shunt.core.identity import ChannelKey
from shunt.domain.enums import (
    ChannelKind,
    CustomerClass,
    DayType,
    Direction,
    ReadType,
    ServiceVoltage,
)
from shunt.domain.feed import group_intervals, group_reads
from shunt.domain.quality import Quality
from shunt.domain.reference import build_reference
from shunt.ingest.catalog import DirectorySource, MappingSource, load_feed, missing_files
from shunt.ingest.commercial import (
    parse_accounts,
    parse_agreements,
    parse_cycles,
    parse_losses,
    parse_network,
)
from shunt.ingest.parties import parse_channels, parse_meters, parse_sites
from shunt.ingest.readings import parse_intervals, parse_reads
from shunt.ingest.spec import FEED_SPECS, known_files, spec_for
from shunt.ingest.tariffs import (
    apply_holidays,
    parse_blocks,
    parse_calendars,
    parse_clock,
    parse_holidays,
    parse_tariffs,
)
from shunt.services.metering import series_for_channel
from tests.builders import instant, minimal_feed


class TestSpec:
    def test_every_spec_has_a_filename_and_required_columns(self):
        for spec in FEED_SPECS:
            assert spec.filename.endswith(".csv")
            assert spec.required

    def test_spec_lookup_tolerates_the_extension(self):
        assert spec_for("reads.csv").name == "reads"
        with pytest.raises(IngestError):
            spec_for("invoices")

    def test_known_files_lists_every_spec(self):
        assert len(known_files()) == len(FEED_SPECS)

    def test_missing_and_unknown_columns_are_reported(self):
        spec = spec_for("sites")
        assert spec.missing_columns(["name"]) == ("site_id",)
        assert spec.unknown_columns(["site_id", "colour"]) == ("colour",)


class TestParties:
    def test_sites_parse_with_defaults_and_tags(self):
        sites = parse_sites("site_id,name,customer_class,tags\nS-1,Elm,industrial,solar|ev\n")
        assert sites[0].customer_class is CustomerClass.INDUSTRIAL
        assert sites[0].has_tag("EV")

    def test_duplicate_sites_are_rejected(self):
        with pytest.raises(IngestError):
            parse_sites("site_id\nS-1\nS-1\n")

    def test_duplicate_rows_name_every_line_they_appear_on(self):
        with pytest.raises(IngestError) as caught:
            parse_sites("site_id\nS-1\nS-2\ns-1\n")
        assert caught.value.context["values"] == ["S-1"]
        assert caught.value.context["lines"] == [2, 4]

    def test_a_record_the_model_refuses_is_reported_at_its_line(self):
        text = "site_id,connected_on,disconnected_on\nS-1,,\nS-2,2020-01-02,2020-01-01\n"
        with pytest.raises(DataError) as caught:
            parse_sites(text)
        assert caught.value.context["line"] == 3
        assert caught.value.context["site_id"] == "S-2"

    def test_channels_take_their_unit_from_the_kind(self):
        channels = parse_channels("meter_id,channel_id,kind,direction\nM-1,2,reactive,export\n")
        assert channels[0].kind is ChannelKind.REACTIVE
        assert channels[0].direction is Direction.EXPORT
        assert not channels[0].is_interval

    def test_channel_multiplier_defaults_to_one(self):
        channels = parse_channels("meter_id,channel_id,multiplier\nM-1,1,\n")
        assert channels[0].multiplier == Decimal(1)

    def test_a_zero_multiplier_is_refused_rather_than_read_as_one(self):
        with pytest.raises(DataError) as caught:
            parse_channels("meter_id,channel_id,multiplier\nM-1,1,0\n")
        assert caught.value.context["line"] == 2

    def test_meters_collect_their_channels(self):
        channels = parse_channels("meter_id,channel_id\nM-1,1\nM-1,2\n")
        meters = parse_meters("meter_id,site_id\nM-1,S-1\n", channels)
        assert meters[0].channel_ids == ("1", "2")

    def test_a_channel_without_a_meter_is_an_error(self):
        channels = parse_channels("meter_id,channel_id\nM-9,1\n")
        with pytest.raises(IngestError):
            parse_meters("meter_id,site_id\nM-1,S-1\n", channels)


class TestCommercial:
    def test_accounts_resolve_their_cycle(self):
        cycles = parse_cycles("cycle_code,kind,anchor_day\nM-15,monthly,15\n")
        accounts = parse_accounts("account_id,cycle_code\nA-1,M-15\n", cycles)
        assert accounts[0].cycle.anchor_day == 15

    def test_an_unknown_cycle_is_an_error(self):
        with pytest.raises(IngestError):
            parse_accounts("account_id,cycle_code\nA-1,NOPE\n", ())

    def test_accounts_without_a_cycle_take_the_default(self):
        accounts = parse_accounts("account_id\nA-1\n")
        assert accounts[0].cycle.code == "MONTHLY-1"

    def test_duplicate_accounts_cycles_and_agreements_are_rejected_with_their_lines(self):
        with pytest.raises(IngestError) as caught:
            parse_accounts("account_id\nA-1\nA-1\n")
        assert caught.value.context["lines"] == [2, 3]
        with pytest.raises(IngestError):
            parse_cycles("cycle_code\nM-1\nM-1\n")
        with pytest.raises(IngestError):
            parse_agreements(
                "agreement_id,account_id,site_id,tariff_code,start_on\n"
                "AG-1,A-1,S-1,T,2026-01-01\n"
                "AG-1,A-2,S-2,T,2026-01-01\n"
            )

    def test_agreements_split_their_meter_list(self):
        text = (
            "agreement_id,account_id,site_id,tariff_code,start_on,meter_ids\n"
            "AG-1,A-1,S-1,T,2026-01-01,M-1|M-2\n"
        )
        assert parse_agreements(text)[0].meter_ids == ("M-1", "M-2")

    def test_overlapping_agreements_are_rejected(self):
        text = (
            "agreement_id,account_id,site_id,tariff_code,start_on\n"
            "AG-1,A-1,S-1,T,2026-01-01\n"
            "AG-2,A-2,S-1,T,2026-02-01\n"
        )
        with pytest.raises(IngestError):
            parse_agreements(text)

    def test_identifiers_with_inner_spaces_join_up_across_files(self):
        cycles = parse_cycles("cycle_code,anchor_day\nMonth 15,15\n")
        accounts = parse_accounts("account_id,cycle_code\nA-1,month  15\n", cycles)
        assert accounts[0].cycle.anchor_day == 15
        model = parse_network("feeder_id,substation_id\nF-1,Sub North\nF-2,SUB_NORTH\n")
        assert len(model.substations) == 1 and len(model.feeders_of("sub north")) == 2

    def test_network_builds_substations_from_the_feeder_rows(self):
        model = parse_network("feeder_id,substation_id,loss_percent\nF-1,SUB,3\nF-2,SUB,4\n")
        assert len(model.substations) == 1 and len(model.feeders) == 2
        assert model.loss_factor_for("F-2", None) == Decimal("1.04")

    def test_a_feeder_without_a_loss_percent_defers_to_the_voltage_table(self):
        model = parse_network("feeder_id,substation_id,loss_percent\nF-1,SUB,\nF-2,SUB,0\n")
        model.losses = parse_losses("voltage,loss_percent\nsecondary,6.5\nprimary,2\n")
        assert model.feeders.require("F-1").loss_percent is None
        assert model.loss_factor_for("F-1", ServiceVoltage.SECONDARY) == Decimal("1.065")
        assert model.loss_factor_for("F-2", ServiceVoltage.SECONDARY) == Decimal(1)
        assert model.loss_factor_for(None, ServiceVoltage.PRIMARY) == Decimal("1.02")
        assert model.loss_factor_for(None, ServiceVoltage.TRANSMISSION) == Decimal(1)

    def test_the_voltage_table_refuses_repeats_and_impossible_figures(self):
        with pytest.raises(IngestError) as caught:
            parse_losses("voltage,loss_percent\nlv,6\nsecondary,7\n")
        assert caught.value.context["lines"] == [2, 3]
        with pytest.raises(IngestError):
            parse_losses("voltage,loss_percent\nprimary,140\n")
        with pytest.raises(IngestError):
            parse_losses("voltage,loss_percent\nwhispering,1\n")


class TestTariffs:
    def test_clock_times_parse_including_midnight_end(self):
        assert parse_clock("00:00") == 0 and parse_clock("24:00") == 1440
        with pytest.raises(IngestError):
            parse_clock("25:00")
        with pytest.raises(IngestError):
            parse_clock("noon")

    def test_blocks_parse_with_an_unbounded_tail(self):
        blocks = parse_blocks("500:0.10|*:0.20")
        assert blocks[0].upper_kwh == Decimal(500)
        assert blocks[1].is_final

    def test_malformed_blocks_are_rejected(self):
        with pytest.raises(IngestError):
            parse_blocks("500-0.10")

    @pytest.mark.parametrize("spec", ["5OO:0.10|*:0.20", "500:0.1O|*:0.20", "500:|*:0.20", "500:nan|*:0.2"])
    def test_a_number_in_a_block_that_does_not_parse_is_an_ingest_error(self, spec):
        with pytest.raises(IngestError):
            parse_blocks(spec)

    def test_a_rate_that_is_not_a_number_names_its_column_and_line(self):
        text = (
            "tariff_code,effective_from,component_code,component_kind,rate\n"
            "T,2026-01-01,SC,fixed,0.40\n"
            "T,2026-01-01,EN,energy,0.1x\n"
        )
        with pytest.raises(IngestError) as caught:
            parse_tariffs(text)
        assert caught.value.context["column"] == "rate" and caught.value.context["line"] == 3

    def test_minimum_bill_amounts_are_checked_like_rates(self):
        text = "tariff_code,effective_from,component_code,component_kind,amount\nT,2026-01-01,MIN,minimum,ten\n"
        with pytest.raises(IngestError) as caught:
            parse_tariffs(text)
        assert caught.value.context["column"] == "amount"

    def test_a_zero_power_factor_threshold_is_refused_rather_than_defaulted(self):
        text = (
            "tariff_code,effective_from,component_code,component_kind,rate,power_factor_threshold\n"
            "T,2026-01-01,PF,reactive,0.01,0\n"
        )
        with pytest.raises(TariffError):
            parse_tariffs(text)
        defaulted = parse_tariffs(text.replace(",0\n", ",\n"))
        assert defaulted[0].versions[0].components[0].power_factor_threshold == Decimal("0.95")

    def test_components_of_one_version_are_gathered(self):
        text = (
            "tariff_code,effective_from,component_code,component_kind,rate,basis,blocks\n"
            "T,2026-01-01,SC,fixed,0.40,day,\n"
            "T,2026-01-01,EN,block,,period,500:0.10|*:0.20\n"
        )
        tariff = parse_tariffs(text)[0]
        assert len(tariff.versions) == 1
        assert [c.code for c in tariff.versions[0].components] == ["SC", "EN"]

    def test_two_effective_dates_make_two_versions(self):
        text = (
            "tariff_code,effective_from,effective_to,component_code,component_kind,rate\n"
            "T,2026-01-01,2026-02-01,EN,energy,0.10\n"
            "T,2026-02-01,,EN,energy,0.12\n"
        )
        tariff = parse_tariffs(text)[0]
        assert len(tariff.versions) == 2
        assert tariff.version_on(date(2026, 2, 15)).component("EN").rate.value == Decimal("0.12")

    def test_an_unknown_component_kind_is_an_error(self):
        text = "tariff_code,effective_from,component_code,component_kind,rate\nT,2026-01-01,X,levitation,1\n"
        with pytest.raises(IngestError):
            parse_tariffs(text)

    def test_holidays_find_a_calendar_whose_code_has_a_space(self):
        calendars = parse_calendars(
            "calendar_code,season,day_type,period,period_kind,start_time,end_time\n"
            "Tou Res,All Year,weekday,OFF,off_peak,00:00,24:00\n"
            "TOU_RES,all  year,holiday,OFF,off_peak,00:00,24:00\n"
        )
        assert len(calendars) == 1 and calendars[0].code == "TOU_RES"
        holidays = parse_holidays("calendar_code,holiday_on\ntou res,2026-01-01\n")
        calendar = apply_holidays(calendars, holidays)[0]
        assert calendar.day_type_for(date(2026, 1, 1)) is DayType.HOLIDAY

    def test_rows_of_one_tariff_group_however_the_code_is_spaced(self):
        text = (
            "tariff_code,effective_from,component_code,component_kind,rate\n"
            "Res Flat,2026-01-01,SC,fixed,0.40\n"
            "RES_FLAT,2026-01-01,EN,energy,0.10\n"
        )
        tariffs = parse_tariffs(text)
        assert len(tariffs) == 1 and len(tariffs[0].versions[0].components) == 2

    def test_calendars_and_holidays_parse(self):
        calendars = parse_calendars(
            "calendar_code,season,season_start,season_end,day_type,period,period_kind,start_time,end_time\n"
            "C,ALL,01-01,12-31,weekday,OFF,off_peak,00:00,24:00\n"
        )
        assert calendars[0].code == "C"
        holidays = parse_holidays("calendar_code,holiday_on\nC,2026-01-01\n")
        assert holidays["C"] == (date(2026, 1, 1),)


class TestReadings:
    def test_reads_parse_and_group(self):
        reads = parse_reads(
            "meter_id,channel_id,read_on,register,read_type\n"
            "M-1,1,2026-01-01,100,actual\n"
            "M-1,1,2026-02-01,180,estimated\n"
        )
        assert reads[1].read_type is ReadType.ESTIMATED
        grouped = group_reads(reads)
        assert len(grouped[ChannelKey.of("M-1", "1")]) == 2

    def test_two_reads_on_one_day_are_rejected(self):
        with pytest.raises(IngestError):
            parse_reads(
                "meter_id,channel_id,read_on,register\nM-1,1,2026-01-01,100\nM-1,1,2026-01-01,120\n"
            )

    def test_intervals_take_their_duration_from_the_channel(self):
        records = parse_intervals(
            "meter_id,channel_id,start,value\nM-1,1,2026-01-01T00:00:00Z,1\n",
            resolutions={ChannelKey.of("M-1", "1"): 60},
        )
        assert records[0].duration_minutes == 60

    @pytest.mark.parametrize("spelling", ["nan", "NaN", "sNaN", "inf", "-Infinity"])
    def test_a_reading_that_is_not_a_finite_number_is_refused(self, spelling):
        text = (
            "meter_id,channel_id,start,value\n"
            "M-1,1,2026-01-01T00:00:00Z,1\n"
            f"M-1,1,2026-01-01T01:00:00Z,{spelling}\n"
        )
        with pytest.raises(IngestError) as caught:
            parse_intervals(text, default_duration=60)
        assert caught.value.context["line"] == 3 and caught.value.context["column"] == "value"

    def test_optional_numbers_are_held_to_the_same_rule(self):
        with pytest.raises(IngestError):
            parse_sites("site_id,floor_area_sqm\nS-1,Infinity\n")
        with pytest.raises(IngestError):
            parse_reads("meter_id,channel_id,read_on,register\nM-1,1,2026-01-01,NaN\n")

    def test_two_rows_for_one_interval_name_both_lines(self):
        text = (
            "meter_id,channel_id,start,value\n"
            "M-1,1,2026-01-01T00:00:00Z,1\n"
            "M-1,1,2026-01-01T01:00:00Z,2\n"
            "m-1,1,2026-01-01T00:00:00+00:00,1\n"
        )
        with pytest.raises(IngestError) as caught:
            parse_intervals(text, default_duration=60)
        assert caught.value.context["lines"] == [2, 4]

    def test_local_timestamps_repeating_across_the_autumn_change_are_caught(self):
        # Without an offset a stamp is read as UTC, so a head-end that writes
        # local wall time repeats 01:00 on the 25-hour day.
        text = (
            "meter_id,channel_id,start,value\n"
            "M-1,1,2026-11-01T00:00:00,1\n"
            "M-1,1,2026-11-01T01:00:00,1\n"
            "M-1,1,2026-11-01T01:00:00,1\n"
        )
        with pytest.raises(IngestError) as caught:
            parse_intervals(text, default_duration=60)
        assert caught.value.context["lines"] == [3, 4]

    def test_offsets_keep_the_repeated_hour_apart(self):
        text = (
            "meter_id,channel_id,start,value\n"
            "M-1,1,2026-11-01T01:00:00-04:00,1\n"
            "M-1,1,2026-11-01T01:00:00-05:00,2\n"
        )
        records = parse_intervals(text, default_duration=60)
        assert [record.start.hour for record in records] == [5, 6]

    def test_a_row_whose_length_is_not_the_channel_resolution_is_refused(self):
        text = "meter_id,channel_id,start,duration_minutes,value\nM-1,1,2026-01-01T00:00:00Z,30,1\n"
        with pytest.raises(IngestError) as caught:
            parse_intervals(text, resolutions={ChannelKey.of("M-1", "1"): 60})
        assert caught.value.context["line"] == 2 and caught.value.context["expected"] == 60

    def test_a_row_between_interval_boundaries_is_refused(self):
        text = "meter_id,channel_id,start,value\nM-1,1,2026-01-01T00:00:00Z,1\nM-1,1,2026-01-01T00:40:00Z,1\n"
        with pytest.raises(IngestError) as caught:
            parse_intervals(text, default_duration=30)
        assert caught.value.context["line"] == 3

    def test_intervals_group_and_sort(self):
        text = (
            "meter_id,channel_id,start,value\n"
            "M-1,1,2026-01-01T01:00:00Z,2\n"
            "M-1,1,2026-01-01T00:00:00Z,1\n"
        )
        grouped = group_intervals(parse_intervals(text, default_duration=60))
        assert [record.value for record in grouped[ChannelKey.of("M-1", "1")]] == [Decimal(1), Decimal(2)]

    def test_series_for_a_channel_with_no_data_is_blank(self):
        channels = parse_channels("meter_id,channel_id,resolution_minutes\nM-1,1,60\n")
        built = series_for_channel({}, channels[0], instant(), instant(hour=3))
        assert built.count == 3 and built.worst_quality() is Quality.MISSING

    def test_series_for_a_channel_with_no_data_and_no_window_is_an_error(self):
        channels = parse_channels("meter_id,channel_id,resolution_minutes\nM-1,1,60\n")
        with pytest.raises(IngestError):
            series_for_channel({}, channels[0])


class TestCatalogAndReference:
    def test_a_missing_mandatory_file_is_named(self):
        source = MappingSource({"sites": "site_id\nS-1\n"})
        assert "meters.csv" in missing_files(source)
        with pytest.raises(IngestError):
            load_feed(source)

    def test_a_minimal_feed_loads_clean(self):
        feed = minimal_feed()
        assert not feed.diagnostics.has_errors
        assert feed.reference.describe().startswith("1 sites")

    def test_readings_for_an_unknown_channel_are_flagged(self):
        feed = minimal_feed(
            intervals="meter_id,channel_id,start,value\nM-9,1,2026-01-01T00:00:00Z,1\n"
        )
        codes = feed.diagnostics.by_code()
        assert "reading.unknown_meter" in codes

    def test_validation_catches_a_dangling_tariff(self):
        data = build_reference(
            sites=parse_sites("site_id\nS-1\n"),
            accounts=parse_accounts("account_id\nA-1\n"),
            agreements=parse_agreements(
                "agreement_id,account_id,site_id,tariff_code,start_on\nAG-1,A-1,S-1,NOPE,2026-01-01\n"
            ),
        )
        log = data.validate()
        assert "agreement.unknown_tariff" in log.by_code()

    def test_cross_file_problems_reach_the_feed_diagnostics(self):
        feed = minimal_feed(
            agreements=(
                "agreement_id,account_id,site_id,tariff_code,start_on\n"
                "AG-1,A-1,S-1,NOPE,2020-01-01\n"
            )
        )
        assert "agreement.unknown_tariff" in feed.diagnostics.by_code()
        assert feed.diagnostics.has_errors

    def test_an_error_while_loading_names_the_file_and_line(self):
        with pytest.raises(IngestError) as caught:
            minimal_feed(intervals="meter_id,channel_id,start,value\nM-1,1,2026-01-01T00:00:00Z,lots\n")
        assert caught.value.context["file"] == "intervals.csv"
        assert caught.value.context["line"] == 2
        assert "file=intervals.csv" in str(caught.value)

    def test_a_parse_error_in_a_reference_file_names_that_file(self):
        with pytest.raises(DataError) as caught:
            minimal_feed(meters="meter_id,site_id,installed_on,removed_on\nM-1,S-1,2026-02-01,2026-01-01\n")
        assert caught.value.context["file"] == "meters.csv"
        assert caught.value.context["line"] == 2

    def test_lookups_normalise_the_identifier_like_the_model_does(self):
        data = build_reference(
            sites=parse_sites("site_id\nSite 1\n"),
            meters=parse_meters("meter_id,site_id\nM-1,site 1\n"),
        )
        assert [meter.meter_id for meter in data.meters_for_site("SITE 1")] == ["M-1"]

    def test_a_feed_can_carry_loss_factors_by_voltage(self):
        feed = minimal_feed(losses="voltage,loss_percent\nsecondary,5\n")
        assert feed.reference.network.loss_factor_for(None, ServiceVoltage.SECONDARY) == Decimal("1.05")
        assert minimal_feed().reference.network.loss_factor_for(None, ServiceVoltage.SECONDARY) == 1

    def test_validation_fills_an_empty_log_it_is_given(self):
        data = build_reference(sites=parse_sites("site_id\nS-1\n"))
        log = DiagnosticLog()
        returned = data.validate(log)
        assert returned is log and "site.no_agreement" in log.by_code()

    def test_directory_source_needs_a_directory(self):
        with pytest.raises(IngestError):
            DirectorySource("/nowhere/at/all")

    def test_a_byte_order_mark_before_a_quoted_header_is_dropped(self, tmp_path):
        (tmp_path / "sites.csv").write_bytes(b'\xef\xbb\xbf"site_id","name"\r\nS-1,Elm\r\n')
        text = DirectorySource(tmp_path).read("sites")
        assert parse_sites(text)[0].name == "Elm"
        in_memory = MappingSource({"sites": '\ufeff"site_id","name"\nS-1,Elm\n'}).read("sites")
        assert parse_sites(in_memory)[0].name == "Elm"

    def test_bytes_that_are_not_utf8_are_reported_with_the_file_and_line(self, tmp_path):
        (tmp_path / "sites.csv").write_bytes(b"site_id,name\nS-1,Elm\nS-2,Caf\xe9 Rouge\n")
        with pytest.raises(IngestError) as caught:
            DirectorySource(tmp_path).read("sites")
        assert caught.value.context["file"] == "sites.csv"
        assert caught.value.context["line"] == 3

    def test_a_feed_in_another_encoding_can_be_declared(self, tmp_path):
        (tmp_path / "sites.csv").write_bytes(b"site_id,name\nS-2,Caf\xe9 Rouge\n")
        text = DirectorySource(tmp_path, encoding="latin-1").read("sites")
        assert parse_sites(text)[0].name == "Caf\u00e9 Rouge"

    def test_an_unknown_encoding_is_refused_up_front(self, tmp_path):
        with pytest.raises(IngestError):
            DirectorySource(tmp_path, encoding="klingon")

    def test_sample_feed_loads_without_errors(self, sample_feed):
        assert not sample_feed.diagnostics.has_errors
        assert len(sample_feed.reference.sites) == 5
        assert sample_feed.has_interval_data
