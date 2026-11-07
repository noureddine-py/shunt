"""Reading tariffs, calendars and holidays.

Tariffs arrive one *component* per row rather than one tariff per row, because
a tariff is a set of charges and a published rate sheet is exactly that list.
Rows sharing a tariff code and effective date make up one version.

Block structures are written in a single field as ``upper:rate`` pairs
separated by ``|``, with ``*`` for the final unbounded block::

    500:0.1042|1000:0.1385|*:0.1721
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from shunt.core.errors import DataError, IngestError
from shunt.core.money import Money, Rate
from shunt.core.units import Unit, to_decimal
from shunt.model.calendarspec import DaySchedule, Season, TouCalendar, TouWindow
from shunt.model.enums import CustomerClass, DayType, Direction, PeriodKind
from shunt.model.tariff import (
    Block,
    BlockEnergyCharge,
    DemandCharge,
    EnergyCharge,
    ExportCredit,
    FixedCharge,
    MinimumCharge,
    RateComponent,
    ReactiveCharge,
    Tariff,
    TariffVersion,
)

from .coerce import (
    field_date,
    field_decimal,
    field_enum,
    field_id,
    field_text,
    located,
    optional_date,
    optional_decimal,
)
from .spec import spec_for
from .textio import Row, read_records

__all__ = ["parse_tariffs", "parse_calendars", "parse_holidays", "parse_blocks", "parse_clock"]


def parse_clock(text: str) -> int:
    """Parse ``HH:MM`` into minutes past midnight; ``24:00`` is the day end."""

    raw = text.strip()
    parts = raw.split(":")
    if len(parts) != 2:
        raise IngestError("not a clock time", value=text)
    try:
        hours, minutes = int(parts[0]), int(parts[1])
    except ValueError as exc:
        raise IngestError("not a clock time", value=text) from exc
    if not 0 <= hours <= 24 or not 0 <= minutes < 60:
        raise IngestError("clock time out of range", value=text)
    total = hours * 60 + minutes
    if total > 1440:
        raise IngestError("clock time out of range", value=text)
    return total


def parse_blocks(text: str, currency: str = "USD") -> tuple[Block, ...]:
    """Parse a ``upper:rate|upper:rate|*:rate`` block specification."""

    entries = [part.strip() for part in text.split("|") if part.strip()]
    if not entries:
        raise IngestError("empty block specification", value=text)
    blocks: list[Block] = []
    for entry in entries:
        pieces = entry.split(":")
        if len(pieces) != 2:
            raise IngestError("block must be written upper:rate", value=entry)
        upper_text, rate_text = pieces[0].strip(), pieces[1].strip()
        upper = None if upper_text in ("*", "", "inf") else _block_number(upper_text, entry, "block bound")
        blocks.append(Block(upper, Rate(_block_number(rate_text, entry, "block rate"), currency, Unit.KWH)))
    return tuple(blocks)


def _block_number(text: str, entry: str, what: str) -> Decimal:
    """One number inside a block entry, refused the way a column would be.

    ``Decimal(text)`` raised :class:`decimal.InvalidOperation` here, which is
    not an engine error, so a typo in a rate sheet surfaced as a traceback.
    """

    try:
        value = to_decimal(text)
    except DataError as exc:
        raise IngestError(f"{what} is not a number", value=entry) from exc
    if not value.is_finite():
        raise IngestError(f"{what} is not a finite number", value=entry)
    return value


def _month_day(text: str, label: str) -> tuple[int, int]:
    parts = text.strip().split("-")
    if len(parts) != 2:
        raise IngestError(f"{label} must be written MM-DD", value=text)
    try:
        return int(parts[0]), int(parts[1])
    except ValueError as exc:
        raise IngestError(f"{label} must be written MM-DD", value=text) from exc


def _component_from_row(row: Row, currency: str) -> RateComponent:
    kind = field_text(row, "component_kind").strip().lower()
    code = field_text(row, "component_code")
    description = field_text(row, "description", "")
    period = row.optional("tou_period")

    if kind in ("fixed", "standing", "service"):
        return FixedCharge(
            code=code,
            description=description,
            rate=Rate(field_decimal(row, "rate"), currency, Unit.NONE),
            basis=field_text(row, "basis", "day"),
        )
    if kind in ("energy", "consumption"):
        return EnergyCharge(
            code=code,
            description=description,
            rate=Rate(field_decimal(row, "rate"), currency, Unit.KWH),
            tou_period=period,
            direction=field_enum(row, "direction", Direction.parse, Direction.IMPORT),
        )
    if kind in ("block", "blocks", "tiered"):
        return BlockEnergyCharge(
            code=code,
            description=description,
            blocks=parse_blocks(field_text(row, "blocks"), currency),
            basis=field_text(row, "basis", "period"),
            tou_period=period,
        )
    if kind in ("demand", "capacity"):
        return DemandCharge(
            code=code,
            description=description,
            rate=Rate(field_decimal(row, "rate"), currency, Unit.KW),
            tou_period=period,
            ratchet_percent=optional_decimal(row, "ratchet_percent"),
            minimum_kw=optional_decimal(row, "minimum_kw"),
        )
    if kind in ("reactive", "power_factor"):
        return ReactiveCharge(
            code=code,
            description=description,
            rate=Rate(field_decimal(row, "rate"), currency, Unit.KVARH),
            power_factor_threshold=field_decimal(row, "power_factor_threshold", Decimal("0.95")),
        )
    if kind in ("minimum", "minimum_bill"):
        return MinimumCharge(
            code=code,
            description=description,
            amount=Money(field_decimal(row, "amount"), currency),
        )
    if kind in ("credit", "export", "feed_in"):
        return ExportCredit(
            code=code,
            description=description,
            rate=Rate(field_decimal(row, "rate"), currency, Unit.KWH),
            tou_period=period,
        )
    raise IngestError("unknown component kind", line=row.line, value=kind)


def parse_tariffs(text: str) -> tuple[Tariff, ...]:
    """Read ``tariffs.csv`` into tariffs with their versions and components."""

    spec = spec_for("tariffs")
    _, rows = read_records(text, required=spec.required)

    names: dict[str, str] = {}
    classes: dict[str, CustomerClass] = {}
    versions: dict[tuple[str, date], dict[str, object]] = {}
    order: list[tuple[str, date]] = []

    for row in rows:
        code = field_id(row, "tariff_code", "tariff code")
        effective_from = field_date(row, "effective_from")
        currency = field_text(row, "currency", "USD").upper()
        key = (code, effective_from)
        if key not in versions:
            versions[key] = {
                "effective_to": optional_date(row, "effective_to"),
                "calendar_code": row.optional("calendar_code"),
                "currency": currency,
                "components": [],
            }
            order.append(key)
        entry = versions[key]
        if entry["currency"] != currency:
            raise IngestError(
                "a tariff version cannot mix currencies",
                tariff_code=code,
                line=row.line,
            )
        components: list[RateComponent] = entry["components"]  # type: ignore[assignment]
        with located(row):
            components.append(_component_from_row(row, currency))
        names.setdefault(code, field_text(row, "name", ""))
        if row.has("customer_class"):
            classes[code] = field_enum(row, "customer_class", CustomerClass.parse, CustomerClass.RESIDENTIAL)

    by_code: dict[str, list[TariffVersion]] = {}
    for code, effective_from in order:
        entry = versions[(code, effective_from)]
        by_code.setdefault(code, []).append(
            TariffVersion(
                effective_from=effective_from,
                components=tuple(entry["components"]),  # type: ignore[arg-type]
                effective_to=entry["effective_to"],  # type: ignore[arg-type]
                calendar_code=entry["calendar_code"],  # type: ignore[arg-type]
                currency=entry["currency"],  # type: ignore[arg-type]
            )
        )
    return tuple(
        Tariff(
            code=code,
            name=names.get(code, ""),
            customer_class=classes.get(code, CustomerClass.RESIDENTIAL),
            versions=tuple(items),
        )
        for code, items in by_code.items()
    )


def parse_calendars(text: str) -> tuple[TouCalendar, ...]:
    """Read ``calendars.csv`` into time-of-use calendars."""

    spec = spec_for("calendars")
    _, rows = read_records(text, required=spec.required)

    seasons: dict[str, dict[str, Season]] = {}
    windows: dict[str, dict[tuple[str, DayType], list[TouWindow]]] = {}
    names: dict[str, str] = {}

    for row in rows:
        code = field_id(row, "calendar_code", "calendar code")
        season_name = field_id(row, "season", "season name")
        names.setdefault(code, field_text(row, "name", ""))
        season_store = seasons.setdefault(code, {})
        with located(row):
            if season_name not in season_store:
                start_month, start_day = _month_day(field_text(row, "season_start", "01-01"), "season_start")
                end_month, end_day = _month_day(field_text(row, "season_end", "12-31"), "season_end")
                season_store[season_name] = Season(season_name, start_month, start_day, end_month, end_day)
            day_type = field_enum(row, "day_type", DayType.parse, DayType.WEEKDAY)
            window = TouWindow(
                period=field_text(row, "period"),
                kind=field_enum(row, "period_kind", PeriodKind.parse, PeriodKind.OFF_PEAK),
                start_minute=parse_clock(field_text(row, "start_time")),
                end_minute=parse_clock(field_text(row, "end_time")),
            )
        windows.setdefault(code, {}).setdefault((season_name, day_type), []).append(window)

    calendars: list[TouCalendar] = []
    for code, season_store in seasons.items():
        schedules = tuple(
            DaySchedule(season, day_type, tuple(items))
            for (season, day_type), items in windows.get(code, {}).items()
        )
        calendars.append(
            TouCalendar(
                code=code,
                name=names.get(code, ""),
                seasons=tuple(season_store.values()),
                schedules=schedules,
            )
        )
    return tuple(calendars)


def parse_holidays(text: str) -> dict[str, tuple[date, ...]]:
    """Read ``holidays.csv`` into holiday dates keyed by calendar code."""

    spec = spec_for("holidays")
    _, rows = read_records(text, required=spec.required)
    holidays: dict[str, list[date]] = {}
    for row in rows:
        code = field_id(row, "calendar_code", "calendar code")
        holidays.setdefault(code, []).append(field_date(row, "holiday_on"))
    return {code: tuple(sorted(set(days))) for code, days in holidays.items()}


def apply_holidays(
    calendars: Sequence[TouCalendar],
    holidays: dict[str, tuple[date, ...]],
) -> tuple[TouCalendar, ...]:
    """Attach parsed holidays to the calendars they belong to."""

    return tuple(
        calendar.with_holidays(holidays[calendar.code]) if calendar.code in holidays else calendar
        for calendar in calendars
    )
