"""Loading a whole feed.

A *feed* is a directory of CSV files, or anything else that can hand back the
text of a named file.  :class:`FeedSource` is that abstraction, which is what
lets the tests drive the loader from dictionaries and the CLI drive it from a
directory without either knowing about the other.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from ..core.diagnostics import DiagnosticLog
from ..core.identity import ChannelKey
from ..errors import IngestError
from ..model.reading import IntervalRecord, RegisterRead
from .commercial import parse_accounts, parse_agreements, parse_cycles, parse_network
from .parties import parse_channels, parse_meters, parse_sites
from .readings import group_intervals, group_reads, parse_intervals, parse_reads
from .reference import ReferenceData, build_reference
from .spec import FEED_SPECS, spec_for
from .tariffs import apply_holidays, parse_calendars, parse_holidays, parse_tariffs

__all__ = ["FeedSource", "MappingSource", "DirectorySource", "Feed", "load_feed", "missing_files"]


class FeedSource(Protocol):
    """Anything that can produce the text of a named feed file."""

    def read(self, name: str) -> str | None:  # pragma: no cover - protocol
        ...

    def names(self) -> tuple[str, ...]:  # pragma: no cover - protocol
        ...


class MappingSource:
    """A feed held in memory, keyed by file name with or without ``.csv``."""

    __slots__ = ("_files",)

    def __init__(self, files: Mapping[str, str]) -> None:
        self._files = {key.strip().lower().removesuffix(".csv"): value for key, value in files.items()}

    def read(self, name: str) -> str | None:
        return self._files.get(name.strip().lower().removesuffix(".csv"))

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._files))


class DirectorySource:
    """A feed on disk: one CSV file per table."""

    __slots__ = ("root", "encoding")

    def __init__(self, root: str | Path, encoding: str = "utf-8") -> None:
        self.root = Path(root)
        self.encoding = encoding
        if not self.root.is_dir():
            raise IngestError("feed directory does not exist", path=str(self.root))

    def read(self, name: str) -> str | None:
        path = self.root / f"{name.strip().lower().removesuffix('.csv')}.csv"
        if not path.is_file():
            return None
        return path.read_text(encoding=self.encoding)

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(path.stem for path in self.root.glob("*.csv")))


@dataclass(slots=True)
class Feed:
    """Reference data and meter data, loaded together."""

    reference: ReferenceData
    reads: tuple[RegisterRead, ...] = field(default_factory=tuple)
    intervals: tuple[IntervalRecord, ...] = field(default_factory=tuple)
    diagnostics: DiagnosticLog = field(default_factory=DiagnosticLog)

    def reads_by_channel(self) -> dict[ChannelKey, tuple[RegisterRead, ...]]:
        return group_reads(self.reads)

    def intervals_by_channel(self) -> dict[ChannelKey, tuple[IntervalRecord, ...]]:
        return group_intervals(self.intervals)

    @property
    def has_interval_data(self) -> bool:
        return bool(self.intervals)

    def describe(self) -> str:
        return (
            f"{self.reference.describe()}; {len(self.reads)} reads, "
            f"{len(self.intervals)} intervals, {len(self.diagnostics)} diagnostics"
        )


def missing_files(source: FeedSource) -> tuple[str, ...]:
    """The mandatory feed files the source cannot produce."""

    return tuple(spec.filename for spec in FEED_SPECS if spec.mandatory and source.read(spec.name) is None)


def load_feed(source: FeedSource, validate: bool = True) -> Feed:
    """Load every file the source offers, in dependency order."""

    absent = missing_files(source)
    if absent:
        raise IngestError("feed is missing mandatory files", files=list(absent))

    diagnostics = DiagnosticLog()
    sites = parse_sites(_require(source, "sites"))
    channels_text = source.read("channels")
    channels = parse_channels(channels_text) if channels_text else ()
    meters = parse_meters(_require(source, "meters"), channels)

    cycles_text = source.read("cycles")
    cycles = parse_cycles(cycles_text) if cycles_text else ()
    accounts = parse_accounts(_require(source, "accounts"), cycles)
    agreements = parse_agreements(_require(source, "agreements"))

    tariffs = parse_tariffs(_require(source, "tariffs"))
    calendars_text = source.read("calendars")
    calendars = parse_calendars(calendars_text) if calendars_text else ()
    holidays_text = source.read("holidays")
    if holidays_text:
        calendars = apply_holidays(calendars, parse_holidays(holidays_text))

    network_text = source.read("network")
    network = parse_network(network_text) if network_text else None

    reference = build_reference(
        sites=sites,
        meters=meters,
        accounts=accounts,
        agreements=agreements,
        tariffs=tariffs,
        calendars=calendars,
        cycles=cycles,
        network=network,
    )

    reads_text = source.read("reads")
    reads = parse_reads(reads_text) if reads_text else ()
    intervals_text = source.read("intervals")
    resolutions = {
        channel.key: channel.resolution_minutes
        for meter in reference.meters
        for channel in meter.channels
        if channel.resolution_minutes is not None
    }
    intervals = parse_intervals(intervals_text, resolutions=resolutions) if intervals_text else ()

    if validate:
        reference.validate(diagnostics)
        _check_readings(reference, reads, intervals, diagnostics)
    return Feed(reference, reads, intervals, diagnostics)


def _require(source: FeedSource, name: str) -> str:
    text = source.read(name)
    if text is None:
        raise IngestError("feed file is missing", file=spec_for(name).filename)
    return text


def _check_readings(
    reference: ReferenceData,
    reads: tuple[RegisterRead, ...],
    intervals: tuple[IntervalRecord, ...],
    diagnostics: DiagnosticLog,
) -> None:
    """Warn about readings whose channel is not in the reference data."""

    seen: set[str] = set()
    for key in [read.key for read in reads] + [record.key for record in intervals]:
        marker = str(key)
        if marker in seen:
            continue
        seen.add(marker)
        meter = reference.meters.get(key.meter_id)
        if meter is None:
            diagnostics.error(
                "reading.unknown_meter",
                "readings arrived for a meter that is not in the reference data",
                channel=marker,
            )
        elif not meter.has_channel(key.channel_id):
            diagnostics.error(
                "reading.unknown_channel",
                "readings arrived for a channel the meter does not have",
                channel=marker,
            )
