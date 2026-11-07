"""Tariff structures.

The classes here are *declarations*: what a tariff charges for, in what units,
under what conditions.  None of them knows how to read a meter.  Turning a
declaration plus a set of determinants into money is the job of
:mod:`shunt.engine.tariff.components`, which keeps published rate structures separate
from the arithmetic that applies them.

A tariff is versioned.  Rates change on a date, and a billing period that
straddles the change is split and rated against both versions, so
:meth:`Tariff.versions_between` is the entry point the rating engine uses.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from shunt.core.errors import TariffError
from shunt.core.identity import normalise_id
from shunt.core.money import Money, Rate
from shunt.core.registry import Registry
from shunt.core.units import Unit, to_decimal

from .enums import ChargeKind, CustomerClass, Direction

__all__ = [
    "RateComponent",
    "FixedCharge",
    "EnergyCharge",
    "Block",
    "BlockEnergyCharge",
    "DemandCharge",
    "ReactiveCharge",
    "MinimumCharge",
    "ExportCredit",
    "TariffVersion",
    "Tariff",
    "TariffLibrary",
]


@dataclass(frozen=True, slots=True)
class RateComponent:
    """Base class for everything a tariff can charge for."""

    code: str
    description: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "code", normalise_id(self.code, "component code"))

    @property
    def kind(self) -> ChargeKind:  # pragma: no cover - overridden everywhere
        raise NotImplementedError

    @property
    def period(self) -> str | None:
        """The time-of-use period this component is restricted to, if any."""

        return None

    @property
    def is_time_of_use(self) -> bool:
        return self.period is not None

    def describe(self) -> str:
        return f"{self.code} ({self.kind.label})"


@dataclass(frozen=True, slots=True)
class FixedCharge(RateComponent):
    """A standing charge, levied per day or once per billing period."""

    rate: Rate = Rate.zero()
    basis: str = "day"

    def __post_init__(self) -> None:
        RateComponent.__post_init__(self)
        if self.basis not in ("day", "period"):
            raise TariffError("fixed charge basis must be 'day' or 'period'", code=self.code, basis=self.basis)
        if self.rate.value < 0:
            raise TariffError("fixed charge must not be negative", code=self.code)

    @property
    def kind(self) -> ChargeKind:
        return ChargeKind.FIXED

    @property
    def is_daily(self) -> bool:
        return self.basis == "day"


@dataclass(frozen=True, slots=True)
class EnergyCharge(RateComponent):
    """A flat price per kWh, optionally restricted to one TOU period."""

    rate: Rate = Rate.zero()
    tou_period: str | None = None
    direction: Direction = Direction.IMPORT

    def __post_init__(self) -> None:
        RateComponent.__post_init__(self)
        if self.tou_period is not None:
            object.__setattr__(self, "tou_period", normalise_id(self.tou_period, "period name"))
        if self.rate.per.dimension is not Unit.KWH.dimension:
            raise TariffError("energy charge must be priced per energy unit", code=self.code)

    @property
    def kind(self) -> ChargeKind:
        return ChargeKind.ENERGY

    @property
    def period(self) -> str | None:
        return self.tou_period


@dataclass(frozen=True, slots=True)
class Block:
    """One tier of a block tariff: everything up to ``upper_kwh``, at ``rate``."""

    upper_kwh: Decimal | None
    rate: Rate

    def __post_init__(self) -> None:
        if self.upper_kwh is not None:
            upper = to_decimal(self.upper_kwh)
            if upper <= 0:
                raise TariffError("block threshold must be positive", upper=str(upper))
            object.__setattr__(self, "upper_kwh", upper)

    @property
    def is_final(self) -> bool:
        return self.upper_kwh is None


@dataclass(frozen=True, slots=True)
class BlockEnergyCharge(RateComponent):
    """An inclining or declining block structure.

    ``basis`` decides what the thresholds are measured against: ``"period"``
    applies them to the whole billing period, ``"day"`` multiplies each
    threshold by the number of days billed, which is how a block tariff stays
    fair on a short first bill.
    """

    blocks: tuple[Block, ...] = field(default_factory=tuple)
    basis: str = "period"
    tou_period: str | None = None

    def __post_init__(self) -> None:
        RateComponent.__post_init__(self)
        if not self.blocks:
            raise TariffError("block charge has no blocks", code=self.code)
        if self.basis not in ("period", "day"):
            raise TariffError("block basis must be 'period' or 'day'", code=self.code, basis=self.basis)
        if self.tou_period is not None:
            object.__setattr__(self, "tou_period", normalise_id(self.tou_period, "period name"))
        finals = [index for index, block in enumerate(self.blocks) if block.is_final]
        if len(finals) != 1 or finals[0] != len(self.blocks) - 1:
            raise TariffError("exactly the last block may be unbounded", code=self.code)
        # Only the last block is unbounded (checked above), so every earlier one has a limit.
        thresholds = [block.upper_kwh for block in self.blocks[:-1] if block.upper_kwh is not None]
        if any(later <= earlier for earlier, later in zip(thresholds, thresholds[1:])):
            raise TariffError("block thresholds must increase", code=self.code)

    @property
    def kind(self) -> ChargeKind:
        return ChargeKind.ENERGY

    @property
    def period(self) -> str | None:
        return self.tou_period

    @property
    def is_prorated(self) -> bool:
        return self.basis == "day"

    def thresholds(self) -> tuple[Decimal, ...]:
        return tuple(block.upper_kwh for block in self.blocks if block.upper_kwh is not None)


@dataclass(frozen=True, slots=True)
class DemandCharge(RateComponent):
    """A price per kW of billing demand."""

    rate: Rate = Rate.zero(per=Unit.KW)
    tou_period: str | None = None
    #: Billing demand is at least this share of the historic peak.
    ratchet_percent: Decimal | None = None
    #: Billing demand is at least this many kW, whatever the meter says.
    minimum_kw: Decimal | None = None

    def __post_init__(self) -> None:
        RateComponent.__post_init__(self)
        if self.tou_period is not None:
            object.__setattr__(self, "tou_period", normalise_id(self.tou_period, "period name"))
        for name in ("ratchet_percent", "minimum_kw"):
            value = getattr(self, name)
            if value is None:
                continue
            number = to_decimal(value)
            if number < 0:
                raise TariffError(f"{name} must not be negative", code=self.code)
            object.__setattr__(self, name, number)
        if self.rate.per.dimension is not Unit.KW.dimension:
            raise TariffError("demand charge must be priced per power unit", code=self.code)

    @property
    def kind(self) -> ChargeKind:
        return ChargeKind.DEMAND

    @property
    def period(self) -> str | None:
        return self.tou_period

    @property
    def has_ratchet(self) -> bool:
        return self.ratchet_percent is not None and self.ratchet_percent > 0


@dataclass(frozen=True, slots=True)
class ReactiveCharge(RateComponent):
    """A charge for reactive energy drawn below a power-factor threshold."""

    rate: Rate = Rate.zero(per=Unit.KVARH)
    power_factor_threshold: Decimal = Decimal("0.95")

    def __post_init__(self) -> None:
        RateComponent.__post_init__(self)
        threshold = to_decimal(self.power_factor_threshold)
        if not 0 < threshold <= 1:
            raise TariffError("power factor threshold must be in (0, 1]", code=self.code)
        object.__setattr__(self, "power_factor_threshold", threshold)

    @property
    def kind(self) -> ChargeKind:
        return ChargeKind.REACTIVE


@dataclass(frozen=True, slots=True)
class MinimumCharge(RateComponent):
    """A floor under the whole bill, applied after every other component."""

    amount: Money = Money.zero()

    def __post_init__(self) -> None:
        RateComponent.__post_init__(self)
        if self.amount.is_negative:
            raise TariffError("minimum charge must not be negative", code=self.code)

    @property
    def kind(self) -> ChargeKind:
        return ChargeKind.MINIMUM


@dataclass(frozen=True, slots=True)
class ExportCredit(RateComponent):
    """A credit paid for energy exported to the network."""

    rate: Rate = Rate.zero()
    tou_period: str | None = None

    def __post_init__(self) -> None:
        RateComponent.__post_init__(self)
        if self.tou_period is not None:
            object.__setattr__(self, "tou_period", normalise_id(self.tou_period, "period name"))
        if self.rate.value < 0:
            raise TariffError("export credit is stated as a positive rate", code=self.code)

    @property
    def kind(self) -> ChargeKind:
        return ChargeKind.CREDIT

    @property
    def period(self) -> str | None:
        return self.tou_period


@dataclass(frozen=True, slots=True)
class TariffVersion:
    """The components in force for a span of days."""

    effective_from: date
    components: tuple[RateComponent, ...]
    effective_to: date | None = None
    calendar_code: str | None = None
    currency: str = "USD"
    note: str = ""

    def __post_init__(self) -> None:
        if self.effective_to is not None and self.effective_to <= self.effective_from:
            raise TariffError(
                "tariff version ends on or before it starts",
                effective_from=self.effective_from.isoformat(),
                effective_to=self.effective_to.isoformat(),
            )
        if not self.components:
            raise TariffError("tariff version has no components", effective_from=self.effective_from.isoformat())
        codes = [component.code for component in self.components]
        duplicates = sorted({code for code in codes if codes.count(code) > 1})
        if duplicates:
            raise TariffError("duplicate component codes", codes=duplicates)
        if self.calendar_code is not None:
            object.__setattr__(self, "calendar_code", normalise_id(self.calendar_code, "calendar code"))
        object.__setattr__(self, "currency", self.currency.strip().upper())
        if self.needs_calendar and self.calendar_code is None:
            raise TariffError(
                "a time-of-use component needs a calendar",
                effective_from=self.effective_from.isoformat(),
            )

    @property
    def needs_calendar(self) -> bool:
        return any(component.is_time_of_use for component in self.components)

    def covers(self, day: date) -> bool:
        if day < self.effective_from:
            return False
        return self.effective_to is None or day < self.effective_to

    def components_of(self, kind: ChargeKind) -> tuple[RateComponent, ...]:
        return tuple(component for component in self.components if component.kind is kind)

    def component(self, code: str) -> RateComponent:
        wanted = normalise_id(code, "component code")
        for component in self.components:
            if component.code == wanted:
                return component
        raise TariffError("unknown component", code=code)

    @property
    def minimum(self) -> MinimumCharge | None:
        for component in self.components:
            if isinstance(component, MinimumCharge):
                return component
        return None

    @property
    def tou_periods(self) -> tuple[str, ...]:
        seen: list[str] = []
        for component in self.components:
            period = component.period
            if period is not None and period not in seen:
                seen.append(period)
        return tuple(seen)


@dataclass(frozen=True, slots=True)
class Tariff:
    """A published tariff and every version of it."""

    code: str
    name: str = ""
    customer_class: CustomerClass = CustomerClass.RESIDENTIAL
    versions: tuple[TariffVersion, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        object.__setattr__(self, "code", normalise_id(self.code, "tariff code"))
        if not self.versions:
            raise TariffError("tariff has no versions", code=self.code)
        ordered = tuple(sorted(self.versions, key=lambda v: v.effective_from))
        object.__setattr__(self, "versions", ordered)
        for earlier, later in zip(ordered, ordered[1:]):
            if earlier.effective_to is None:
                raise TariffError(
                    "an open-ended version is followed by another",
                    code=self.code,
                    effective_from=earlier.effective_from.isoformat(),
                )
            if earlier.effective_to > later.effective_from:
                raise TariffError(
                    "tariff versions overlap",
                    code=self.code,
                    effective_to=earlier.effective_to.isoformat(),
                    effective_from=later.effective_from.isoformat(),
                )

    @property
    def starts_on(self) -> date:
        return self.versions[0].effective_from

    @property
    def is_open_ended(self) -> bool:
        return self.versions[-1].effective_to is None

    def version_on(self, day: date) -> TariffVersion:
        for version in self.versions:
            if version.covers(day):
                return version
        raise TariffError("no tariff version covers this date", code=self.code, date=day.isoformat())

    def has_version_on(self, day: date) -> bool:
        return any(version.covers(day) for version in self.versions)

    def versions_between(self, start: date, end: date) -> tuple[tuple[date, date, TariffVersion], ...]:
        """Split ``[start, end)`` into the spans each version is in force for.

        The result covers the whole range or raises: a gap in the version
        history is a tariff error, not something to bill around.
        """

        if end <= start:
            raise TariffError("range runs backwards or is empty", code=self.code)
        spans: list[tuple[date, date, TariffVersion]] = []
        cursor = start
        while cursor < end:
            version = self.version_on(cursor)
            stop = end if version.effective_to is None else min(end, version.effective_to)
            spans.append((cursor, stop, version))
            cursor = stop
        return tuple(spans)

    def describe(self) -> str:
        return f"{self.code} {self.name} [{self.customer_class.label}] {len(self.versions)} versions"


class TariffLibrary:
    """Published tariffs, addressed by code."""

    __slots__ = ("_tariffs",)

    def __init__(self, tariffs: Iterable[Tariff] = ()) -> None:
        self._tariffs: Registry[str, Tariff] = Registry("tariff")
        for tariff in tariffs:
            self._tariffs.add(tariff.code, tariff)

    def add(self, tariff: Tariff, replace: bool = False) -> Tariff:
        return self._tariffs.add(tariff.code, tariff, replace=replace)

    def require(self, code: str) -> Tariff:
        return self._tariffs.require(code.strip().upper())

    def get(self, code: str) -> Tariff | None:
        return self._tariffs.get(code.strip().upper())

    @property
    def codes(self) -> tuple[str, ...]:
        return self._tariffs.keys()

    def for_class(self, customer_class) -> tuple[Tariff, ...]:
        return tuple(tariff for tariff in self._tariffs if tariff.customer_class is customer_class)

    def __contains__(self, code: object) -> bool:
        return isinstance(code, str) and code.strip().upper() in self._tariffs

    def __len__(self) -> int:
        return len(self._tariffs)

    def __iter__(self):
        return iter(self._tariffs)
