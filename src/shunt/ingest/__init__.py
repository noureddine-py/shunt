"""Ingest: turning delimited text into validated domain objects."""

from .catalog import DirectorySource, Feed, FeedSource, MappingSource, load_feed, missing_files
from .commercial import parse_accounts, parse_agreements, parse_cycles, parse_losses, parse_network
from .parties import parse_channels, parse_meters, parse_sites
from .readings import group_intervals, group_reads, parse_intervals, parse_reads, series_for_channel
from .reference import ReferenceData, build_reference
from .spec import FEED_SPECS, FileSpec, describe_feed, known_files, spec_for
from .tariffs import parse_blocks, parse_calendars, parse_holidays, parse_tariffs
from .textio import Row, encode_row, read_records, write_delimited

__all__ = [
    "DirectorySource",
    "FEED_SPECS",
    "Feed",
    "FeedSource",
    "FileSpec",
    "MappingSource",
    "ReferenceData",
    "Row",
    "build_reference",
    "describe_feed",
    "encode_row",
    "group_intervals",
    "group_reads",
    "known_files",
    "load_feed",
    "missing_files",
    "parse_accounts",
    "parse_agreements",
    "parse_blocks",
    "parse_calendars",
    "parse_channels",
    "parse_cycles",
    "parse_holidays",
    "parse_intervals",
    "parse_losses",
    "parse_meters",
    "parse_network",
    "parse_reads",
    "parse_sites",
    "parse_tariffs",
    "read_records",
    "series_for_channel",
    "spec_for",
    "write_delimited",
]
