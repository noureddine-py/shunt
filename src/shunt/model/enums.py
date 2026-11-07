"""The closed vocabularies of the domain.

Every enumeration here is parsed from text at the edge of the system, so each
one carries a :meth:`parse` that accepts the spellings the source systems use
and nothing else.  Unknown values are an error: silently mapping an unknown
read type onto "actual" is how estimated data ends up on a bill.
"""

from __future__ import annotations

from enum import Enum

from shunt.core.errors import DataError
from shunt.core.units import Unit

__all__ = [
    "Direction",
    "ChannelKind",
    "ReadType",
    "MeterStatus",
    "ServiceVoltage",
    "CustomerClass",
    "DayType",
    "PeriodKind",
    "ChargeKind",
    "AdjustmentReason",
    "CycleKind",
    "ProfileClass",
]


class _ParsedEnum(Enum):
    """Base class providing a strict, alias-aware text parser."""

    @classmethod
    def parse(cls, text: str):
        wanted = str(text).strip().lower().replace("-", "_").replace(" ", "_")
        if not wanted:
            raise DataError(f"empty {cls.__name__.lower()}")
        for member in cls:
            if member.name.lower() == wanted:
                return member
            aliases = getattr(member, "aliases", ())
            if wanted in aliases:
                return member
        raise DataError(
            f"unknown {cls.__name__.lower()}",
            value=text,
            known=[m.name.lower() for m in cls],
        )

    @classmethod
    def parse_or(cls, text: str | None, default):
        if text is None or not str(text).strip():
            return default
        return cls.parse(text)


class Direction(_ParsedEnum):
    """Which way energy flows through a channel."""

    IMPORT = ("import", ("delivered", "in", "consumption"))
    EXPORT = ("export", ("received", "out", "generation"))
    NET = ("net", ("netted",))

    def __init__(self, label: str, aliases: tuple[str, ...]) -> None:
        self.label = label
        self.aliases = aliases

    @property
    def sign(self) -> int:
        """The sign the direction contributes to a net position."""

        return -1 if self is Direction.EXPORT else 1


class ChannelKind(_ParsedEnum):
    """What a channel measures, and the unit it is recorded in."""

    ENERGY = ("energy", Unit.KWH, ("kwh", "active_energy"))
    DEMAND = ("demand", Unit.KW, ("kw", "max_demand"))
    REACTIVE = ("reactive", Unit.KVARH, ("kvarh", "reactive_energy"))
    APPARENT = ("apparent", Unit.KVA, ("kva",))

    def __init__(self, label: str, unit: Unit, aliases: tuple[str, ...]) -> None:
        self.label = label
        self.unit = unit
        self.aliases = aliases

    @property
    def is_cumulative(self) -> bool:
        """Whether interval values of this kind add up over a period."""

        return self in (ChannelKind.ENERGY, ChannelKind.REACTIVE)

    @property
    def is_instantaneous(self) -> bool:
        return not self.is_cumulative


class ReadType(_ParsedEnum):
    """How a register read was obtained."""

    ACTUAL = ("actual", True, ("a", "read", "manual"))
    REMOTE = ("remote", True, ("ami", "automated"))
    ESTIMATED = ("estimated", False, ("e", "est"))
    CUSTOMER = ("customer", False, ("self_read",))
    INITIAL = ("initial", True, ("install", "start"))
    FINAL = ("final", True, ("removal", "close"))

    def __init__(self, label: str, is_measured: bool, aliases: tuple[str, ...]) -> None:
        self.label = label
        self.is_measured = is_measured
        self.aliases = aliases

    @property
    def opens_a_period(self) -> bool:
        return self is ReadType.INITIAL

    @property
    def closes_a_period(self) -> bool:
        return self is ReadType.FINAL


class MeterStatus(_ParsedEnum):
    """Where a meter is in its life cycle."""

    ACTIVE = ("active", True, ())
    INACTIVE = ("inactive", False, ("removed", "retired"))
    TEST = ("test", False, ("bench",))
    FAULTED = ("faulted", False, ("failed",))

    def __init__(self, label: str, bills: bool, aliases: tuple[str, ...]) -> None:
        self.label = label
        self.bills = bills
        self.aliases = aliases


class ServiceVoltage(_ParsedEnum):
    """The voltage a site takes supply at; it drives loss factors."""

    SECONDARY = ("secondary", 3, ("lv", "low"))
    PRIMARY = ("primary", 2, ("mv", "medium"))
    SUBTRANSMISSION = ("subtransmission", 1, ("hv",))
    TRANSMISSION = ("transmission", 0, ("ehv", "grid"))

    def __init__(self, label: str, level: int, aliases: tuple[str, ...]) -> None:
        self.label = label
        self.level = level
        self.aliases = aliases

    @property
    def is_metered_at_high_voltage(self) -> bool:
        return self.level <= 1


class CustomerClass(_ParsedEnum):
    """The rate class a site belongs to."""

    RESIDENTIAL = ("residential", ("res", "domestic"))
    SMALL_COMMERCIAL = ("small_commercial", ("smallcom", "gs1"))
    LARGE_COMMERCIAL = ("large_commercial", ("largecom", "gs2"))
    INDUSTRIAL = ("industrial", ("ind",))
    AGRICULTURAL = ("agricultural", ("ag", "irrigation"))
    STREETLIGHT = ("streetlight", ("lighting", "unmetered"))

    def __init__(self, label: str, aliases: tuple[str, ...]) -> None:
        self.label = label
        self.aliases = aliases

    @property
    def is_demand_billed(self) -> bool:
        return self in (
            CustomerClass.LARGE_COMMERCIAL,
            CustomerClass.INDUSTRIAL,
        )


class DayType(_ParsedEnum):
    """The kind of day a calendar assigns to a local date."""

    WEEKDAY = ("weekday", ("business", "workday"))
    WEEKEND = ("weekend", ("saturday_sunday",))
    HOLIDAY = ("holiday", ("public_holiday",))

    def __init__(self, label: str, aliases: tuple[str, ...]) -> None:
        self.label = label
        self.aliases = aliases


class PeriodKind(_ParsedEnum):
    """The kind of a time-of-use period, ordered by how expensive it usually is."""

    OFF_PEAK = ("off_peak", 0, ("off", "base"))
    SHOULDER = ("shoulder", 1, ("mid_peak", "mid"))
    ON_PEAK = ("on_peak", 2, ("peak", "on"))
    CRITICAL = ("critical", 3, ("cpp", "critical_peak"))

    def __init__(self, label: str, rank: int, aliases: tuple[str, ...]) -> None:
        self.label = label
        self.rank = rank
        self.aliases = aliases

    def __lt__(self, other: PeriodKind) -> bool:
        return self.rank < other.rank


class ChargeKind(_ParsedEnum):
    """What a charge line on an invoice represents."""

    FIXED = ("fixed", ("service", "standing"))
    ENERGY = ("energy", ("consumption",))
    DEMAND = ("demand", ("capacity",))
    REACTIVE = ("reactive", ("power_factor",))
    MINIMUM = ("minimum", ("minimum_bill",))
    CREDIT = ("credit", ("export_credit", "feed_in"))
    TAX = ("tax", ("levy",))
    ADJUSTMENT = ("adjustment", ("correction",))

    def __init__(self, label: str, aliases: tuple[str, ...]) -> None:
        self.label = label
        self.aliases = aliases

    @property
    def is_taxable(self) -> bool:
        return self not in (ChargeKind.TAX, ChargeKind.CREDIT)


class AdjustmentReason(_ParsedEnum):
    """Why an amount was added to or removed from an invoice."""

    REBILL = ("rebill", ("recalculation",))
    GOODWILL = ("goodwill", ("courtesy",))
    METER_ERROR = ("meter_error", ("faulty_meter",))
    TARIFF_CORRECTION = ("tariff_correction", ("rate_error",))
    LATE_PAYMENT = ("late_payment", ("penalty",))

    def __init__(self, label: str, aliases: tuple[str, ...]) -> None:
        self.label = label
        self.aliases = aliases

    @property
    def is_customer_favourable(self) -> bool:
        return self in (AdjustmentReason.GOODWILL, AdjustmentReason.METER_ERROR)


class CycleKind(_ParsedEnum):
    """How billing periods are laid out in time."""

    MONTHLY = ("monthly", ("month",))
    QUARTERLY = ("quarterly", ("quarter",))
    FIXED_DAYS = ("fixed_days", ("days", "n_day"))

    def __init__(self, label: str, aliases: tuple[str, ...]) -> None:
        self.label = label
        self.aliases = aliases


class ProfileClass(_ParsedEnum):
    """The standard load profile a non-interval site settles against."""

    DOMESTIC_UNRESTRICTED = ("domestic_unrestricted", ("p1",))
    DOMESTIC_TWO_RATE = ("domestic_two_rate", ("p2",))
    NON_DOMESTIC = ("non_domestic", ("p3",))
    NON_DOMESTIC_EVENING = ("non_domestic_evening", ("p4",))
    UNMETERED = ("unmetered", ("p0", "streetlight"))

    def __init__(self, label: str, aliases: tuple[str, ...]) -> None:
        self.label = label
        self.aliases = aliases

    @property
    def is_domestic(self) -> bool:
        return self.name.startswith("DOMESTIC")
