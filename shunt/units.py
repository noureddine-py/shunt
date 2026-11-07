"""Physical units and quantities.

The engine only ever needs a handful of electrical units, so instead of a
general dimensional-analysis library there is a closed :class:`Unit`
enumeration and a :class:`Quantity` that refuses to mix members of different
dimensions.  Values are :class:`~decimal.Decimal` throughout; floats are
accepted at the boundary and converted through ``str`` so that the usual
binary-fraction surprises never reach a stored figure.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum

from .errors import DataError

__all__ = ["Dimension", "Unit", "Quantity", "to_decimal", "sum_quantities"]


def to_decimal(value: object) -> Decimal:
    """Coerce ``value`` to :class:`Decimal` without going through binary floats.

    Only finite numbers get through. Head-end exports write ``NaN`` for a
    failed interval, and a NaN that slipped in would not fail here but deep in
    billing, where any comparison with it raises ``decimal.InvalidOperation``.
    """

    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, bool):  # bool is an int; refuse it explicitly
        raise DataError("cannot use a boolean as a numeric value", value=value)
    elif isinstance(value, int):
        result = Decimal(value)
    elif isinstance(value, float):
        result = Decimal(str(value))
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise DataError("cannot parse an empty string as a number")
        try:
            result = Decimal(text)
        except ArithmeticError as exc:  # pragma: no cover - message varies
            raise DataError("not a number", value=value) from exc
    else:
        raise DataError("unsupported numeric type", value=type(value).__name__)
    if not result.is_finite():
        raise DataError("not a finite number", value=str(value))
    return result


class Dimension(Enum):
    """What a unit measures.  Only quantities of one dimension may be added."""

    ENERGY = "energy"
    POWER = "power"
    REACTIVE_ENERGY = "reactive_energy"
    APPARENT_POWER = "apparent_power"
    DIMENSIONLESS = "dimensionless"


class Unit(Enum):
    """A unit of measure, with the scale that takes it to its dimension base."""

    KWH = ("kWh", Dimension.ENERGY, Decimal("1"))
    MWH = ("MWh", Dimension.ENERGY, Decimal("1000"))
    WH = ("Wh", Dimension.ENERGY, Decimal("0.001"))
    KW = ("kW", Dimension.POWER, Decimal("1"))
    MW = ("MW", Dimension.POWER, Decimal("1000"))
    KVARH = ("kVArh", Dimension.REACTIVE_ENERGY, Decimal("1"))
    KVA = ("kVA", Dimension.APPARENT_POWER, Decimal("1"))
    NONE = ("", Dimension.DIMENSIONLESS, Decimal("1"))

    def __init__(self, symbol: str, dimension: Dimension, scale: Decimal) -> None:
        self.symbol = symbol
        self.dimension = dimension
        self.scale = scale

    @classmethod
    def parse(cls, text: str) -> Unit:
        wanted = text.strip().lower()
        if wanted in ("", "-", "none"):
            return cls.NONE
        for unit in cls:
            if unit.symbol.lower() == wanted or unit.name.lower() == wanted:
                return unit
        raise DataError("unknown unit", unit=text)

    @property
    def is_energy(self) -> bool:
        return self.dimension is Dimension.ENERGY

    @property
    def is_power(self) -> bool:
        return self.dimension is Dimension.POWER

    def convert_to(self, other: Unit, value: Decimal) -> Decimal:
        """Convert ``value`` from this unit to ``other``."""

        if self is other:
            return value
        if self.dimension is not other.dimension:
            raise DataError(
                "cannot convert between dimensions",
                source=self.symbol,
                target=other.symbol,
            )
        return value * self.scale / other.scale

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.symbol


@dataclass(frozen=True, slots=True, order=False)
class Quantity:
    """A number with a unit attached."""

    value: Decimal
    unit: Unit = Unit.KWH

    def __post_init__(self) -> None:
        object.__setattr__(self, "value", to_decimal(self.value))

    @classmethod
    def energy(cls, value: object, unit: Unit = Unit.KWH) -> Quantity:
        unit_ = unit
        if unit_.dimension is not Dimension.ENERGY:
            raise DataError("not an energy unit", unit=unit_.symbol)
        return cls(to_decimal(value), unit_)

    @classmethod
    def power(cls, value: object, unit: Unit = Unit.KW) -> Quantity:
        if unit.dimension is not Dimension.POWER:
            raise DataError("not a power unit", unit=unit.symbol)
        return cls(to_decimal(value), unit)

    @classmethod
    def zero(cls, unit: Unit = Unit.KWH) -> Quantity:
        return cls(Decimal("0"), unit)

    def to(self, unit: Unit) -> Quantity:
        return Quantity(self.unit.convert_to(unit, self.value), unit)

    def _check(self, other: Quantity) -> None:
        if self.unit.dimension is not other.unit.dimension:
            raise DataError(
                "cannot combine quantities of different dimensions",
                left=self.unit.symbol,
                right=other.unit.symbol,
            )

    def __add__(self, other: Quantity) -> Quantity:
        self._check(other)
        return Quantity(self.value + other.to(self.unit).value, self.unit)

    def __sub__(self, other: Quantity) -> Quantity:
        self._check(other)
        return Quantity(self.value - other.to(self.unit).value, self.unit)

    def __mul__(self, factor: object) -> Quantity:
        return Quantity(self.value * to_decimal(factor), self.unit)

    __rmul__ = __mul__

    def __truediv__(self, divisor: object) -> Quantity:
        divisor_ = to_decimal(divisor)
        if divisor_ == 0:
            raise DataError("division of a quantity by zero", unit=self.unit.symbol)
        return Quantity(self.value / divisor_, self.unit)

    def __neg__(self) -> Quantity:
        return Quantity(-self.value, self.unit)

    def __abs__(self) -> Quantity:
        return Quantity(abs(self.value), self.unit)

    def __lt__(self, other: Quantity) -> bool:
        self._check(other)
        return self.value < other.to(self.unit).value

    def __le__(self, other: Quantity) -> bool:
        self._check(other)
        return self.value <= other.to(self.unit).value

    def __gt__(self, other: Quantity) -> bool:
        return other < self

    def __ge__(self, other: Quantity) -> bool:
        return other <= self

    @property
    def is_zero(self) -> bool:
        return self.value == 0

    @property
    def is_negative(self) -> bool:
        return self.value < 0

    def quantize(self, places: int = 3) -> Quantity:
        exponent = Decimal(1).scaleb(-places)
        return Quantity(self.value.quantize(exponent), self.unit)

    def format(self, places: int = 3) -> str:
        rendered = f"{self.quantize(places).value:f}"
        return f"{rendered} {self.unit.symbol}".strip()

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.format()


def sum_quantities(items: Iterable[Quantity], unit: Unit = Unit.KWH) -> Quantity:
    """Add ``items`` together, converting each into ``unit``."""

    total = Quantity.zero(unit)
    for item in items:
        total = total + item
    return total
