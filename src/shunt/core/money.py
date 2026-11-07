"""Money, rates and the rounding rules that surround them.

Two distinct scales live here.  A :class:`Money` amount is held at the
currency's minor unit (two places for the currencies the engine ships with)
because it is a figure that will appear on an invoice.  A :class:`Rate` is a
price *per unit of something* and is held at six places, because tariffs are
published at fractions of a cent and rounding a rate before multiplying it by
a month of energy moves the bill by real money.

The rule the whole engine follows: multiply at rate precision, round once,
at the point the product becomes a charge line.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal, localcontext

from .errors import BillingError, DataError
from .units import Quantity, Unit, to_decimal

__all__ = [
    "Currency",
    "Money",
    "Rate",
    "RoundingMode",
    "allocate",
    "sum_money",
    "ROUNDING_MODES",
]

RATE_PLACES = 6

ROUNDING_MODES = {"half_even": ROUND_HALF_EVEN, "half_up": ROUND_HALF_UP}

#: Minor-unit exponents for the currencies the engine knows about.
#: ISO 4217 minor units for the currencies that do not use two decimals.
#: Anything not listed has two, like USD and EUR.
_MINOR_UNITS = {
    **dict.fromkeys(("BHD", "IQD", "JOD", "KWD", "LYD", "OMR", "TND"), 3),
    **dict.fromkeys(
        (
            "BIF", "CLP", "DJF", "GNF", "ISK", "JPY", "KMF", "KRW",
            "PYG", "RWF", "UGX", "VND", "VUV", "XAF", "XOF", "XPF",
        ),
        0,
    ),
}


class RoundingMode:
    """Named rounding modes, kept as strings so they survive a config file."""

    HALF_EVEN = "half_even"
    HALF_UP = "half_up"

    @staticmethod
    def resolve(name: str) -> str:
        if name not in ROUNDING_MODES:
            raise DataError("unknown rounding mode", mode=name)
        return ROUNDING_MODES[name]


@dataclass(frozen=True, slots=True)
class Currency:
    """A currency code together with the number of minor-unit places."""

    code: str
    places: int = 2

    @classmethod
    def of(cls, code: str) -> Currency:
        normalised = code.strip().upper()
        if len(normalised) != 3 or not normalised.isalpha():
            raise DataError("not a currency code", code=code)
        return cls(normalised, _MINOR_UNITS.get(normalised, 2))

    @property
    def exponent(self) -> Decimal:
        return Decimal(1).scaleb(-self.places)


@dataclass(frozen=True, slots=True, order=False)
class Money:
    """An amount of money, held at the currency's minor unit."""

    amount: Decimal
    currency: str = "USD"

    def __post_init__(self) -> None:
        object.__setattr__(self, "amount", to_decimal(self.amount))
        object.__setattr__(self, "currency", self.currency.strip().upper())

    @classmethod
    def zero(cls, currency: str = "USD") -> Money:
        return cls(Decimal("0"), currency)

    @classmethod
    def parse(cls, text: str, currency: str = "USD") -> Money:
        cleaned = text.strip().replace(",", "")
        if cleaned.startswith("(") and cleaned.endswith(")"):
            cleaned = "-" + cleaned[1:-1]
        return cls(to_decimal(cleaned), currency)

    def _check(self, other: Money) -> None:
        if self.currency != other.currency:
            raise BillingError(
                "cannot combine amounts in different currencies",
                left=self.currency,
                right=other.currency,
            )

    def __add__(self, other: Money) -> Money:
        self._check(other)
        return Money(self.amount + other.amount, self.currency)

    def __sub__(self, other: Money) -> Money:
        self._check(other)
        return Money(self.amount - other.amount, self.currency)

    def __mul__(self, factor: object) -> Money:
        return Money(self.amount * to_decimal(factor), self.currency)

    __rmul__ = __mul__

    def __truediv__(self, divisor: object) -> Money:
        divisor_ = to_decimal(divisor)
        if divisor_ == 0:
            raise BillingError("division of an amount by zero", currency=self.currency)
        return Money(self.amount / divisor_, self.currency)

    def __neg__(self) -> Money:
        return Money(-self.amount, self.currency)

    def __abs__(self) -> Money:
        return Money(abs(self.amount), self.currency)

    def __lt__(self, other: Money) -> bool:
        self._check(other)
        return self.amount < other.amount

    def __le__(self, other: Money) -> bool:
        self._check(other)
        return self.amount <= other.amount

    def __gt__(self, other: Money) -> bool:
        return other < self

    def __ge__(self, other: Money) -> bool:
        return other <= self

    @property
    def is_zero(self) -> bool:
        return self.amount == 0

    @property
    def is_negative(self) -> bool:
        return self.amount < 0

    def rounded(self, mode: str = RoundingMode.HALF_EVEN) -> Money:
        """Round to the currency's minor unit."""

        exponent = Currency.of(self.currency).exponent
        return Money(self.amount.quantize(exponent, rounding=RoundingMode.resolve(mode)), self.currency)

    def format(self, symbol: str = "") -> str:
        rounded = self.rounded()
        sign = "-" if rounded.amount < 0 else ""
        places = Currency.of(self.currency).places
        body = f"{abs(rounded.amount):,.{places}f}"
        return f"{sign}{symbol}{body}" if symbol else f"{sign}{body} {self.currency}"

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.format()


@dataclass(frozen=True, slots=True)
class Rate:
    """A price per unit, held at :data:`RATE_PLACES` decimal places."""

    value: Decimal
    currency: str = "USD"
    per: Unit = Unit.KWH

    def __post_init__(self) -> None:
        object.__setattr__(self, "value", to_decimal(self.value))
        object.__setattr__(self, "currency", self.currency.strip().upper())

    @classmethod
    def zero(cls, currency: str = "USD", per: Unit = Unit.KWH) -> Rate:
        return cls(Decimal("0"), currency, per)

    def apply(self, quantity: object) -> Money:
        """Multiply by a bare number or a :class:`~shunt.core.units.Quantity`."""

        if isinstance(quantity, Quantity):
            converted = quantity.to(self.per) if quantity.unit is not self.per else quantity
            amount = converted.value
        else:
            amount = to_decimal(quantity)
        with localcontext() as ctx:
            ctx.prec = 34
            return Money(self.value * amount, self.currency)

    def scaled(self, factor: object) -> Rate:
        return Rate(self.value * to_decimal(factor), self.currency, self.per)

    def quantized(self) -> Rate:
        exponent = Decimal(1).scaleb(-RATE_PLACES)
        return Rate(self.value.quantize(exponent, rounding=ROUND_HALF_EVEN), self.currency, self.per)

    @property
    def is_zero(self) -> bool:
        return self.value == 0

    def format(self) -> str:
        return f"{self.quantized().value:f} {self.currency}/{self.per.symbol}".rstrip("/")

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.format()


def sum_money(items: Iterable[Money], currency: str = "USD") -> Money:
    total = Money.zero(currency)
    for item in items:
        total = total + item
    return total


def allocate(amount: Money, weights: Sequence[object], mode: str = RoundingMode.HALF_EVEN) -> list[Money]:
    """Split ``amount`` across ``weights`` so the parts add back to the whole.

    Each part is rounded to the minor unit; the remainder left by rounding is
    handed out one minor unit at a time, largest fractional part first, so the
    result never loses or invents a cent.
    """

    if not weights:
        raise BillingError("cannot allocate across an empty set of weights")
    decimals = [to_decimal(w) for w in weights]
    if any(w < 0 for w in decimals):
        raise BillingError("allocation weights must not be negative")
    total_weight = sum(decimals)
    if total_weight == 0:
        raise BillingError("allocation weights must not all be zero")

    currency = Currency.of(amount.currency)
    exponent = currency.exponent
    target = amount.amount.quantize(exponent, rounding=RoundingMode.resolve(mode))

    raw = [target * w / total_weight for w in decimals]
    floored = [r.quantize(exponent, rounding="ROUND_DOWN") for r in raw]
    allocated = sum(floored)
    remainder = int(((target - allocated) / exponent).to_integral_value())

    # Largest fractional part first, by size: for a negative amount the parts
    # were rounded toward zero, so the leftover is negative and goes to the
    # parts that lost the most, which makes a credit split the mirror image of
    # the same charge.
    order = sorted(range(len(raw)), key=lambda i: (-abs(raw[i] - floored[i]), i))
    step = exponent if remainder >= 0 else -exponent
    for position in range(abs(remainder)):
        index = order[position % len(order)]
        floored[index] += step
    return [Money(value, amount.currency) for value in floored]
