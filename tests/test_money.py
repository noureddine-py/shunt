"""Money, rates, rounding and allocation."""

from decimal import Decimal

import pytest

from shunt.core.errors import BillingError, DataError
from shunt.core.money import Currency, Money, Rate, RoundingMode, allocate, sum_money
from shunt.core.units import Quantity, Unit


def test_currency_normalises_and_validates():
    assert Currency.of("usd").code == "USD"
    with pytest.raises(DataError):
        Currency.of("dollars")


def test_money_parses_accounting_negatives():
    assert Money.parse("(1,234.50)").amount == Decimal("-1234.50")


def test_money_refuses_to_mix_currencies():
    with pytest.raises(BillingError):
        Money("1", "USD") + Money("1", "EUR")


def test_money_rounds_half_even_by_default():
    assert Money("1.005").rounded().amount == Decimal("1.00")
    assert Money("1.015").rounded().amount == Decimal("1.02")


def test_money_rounds_half_up_on_request():
    assert Money("1.005").rounded(RoundingMode.HALF_UP).amount == Decimal("1.01")


def test_money_formats_with_thousands_and_currency():
    assert Money("1234.5").format() == "1,234.50 USD"
    assert Money("-2").format("$") == "-$2.00"


def test_rate_applies_to_a_quantity_and_converts_units():
    rate = Rate("0.10", "USD", Unit.KWH)
    assert rate.apply(Quantity("1", Unit.MWH)).rounded().amount == Decimal("100.00")


def test_rate_keeps_full_precision_until_rounding():
    rate = Rate("0.123456")
    charged = rate.apply(Decimal("1000"))
    assert charged.amount == Decimal("123.456000")
    assert charged.rounded().amount == Decimal("123.46")


def test_sum_money_starts_at_zero():
    assert sum_money([Money("1"), Money("2.5")]).amount == Decimal("3.5")


def test_allocate_hands_out_every_minor_unit():
    parts = allocate(Money("10.00"), [1, 1, 1])
    assert [part.amount for part in parts] == [Decimal("3.34"), Decimal("3.33"), Decimal("3.33")]
    assert sum(part.amount for part in parts) == Decimal("10.00")


def test_allocate_weights_by_size():
    parts = allocate(Money("100.00"), [7, 3])
    assert [part.amount for part in parts] == [Decimal("70.00"), Decimal("30.00")]


def test_allocate_handles_a_negative_total():
    parts = allocate(Money("-0.05"), [1, 1])
    assert sum(part.amount for part in parts) == Decimal("-0.05")


def test_allocate_refuses_empty_or_zero_weights():
    with pytest.raises(BillingError):
        allocate(Money("1"), [])
    with pytest.raises(BillingError):
        allocate(Money("1"), [0, 0])


def test_allocate_refuses_negative_weights():
    with pytest.raises(BillingError):
        allocate(Money("1"), [1, -1])


def test_rate_scaled_and_quantized():
    rate = Rate("0.1234567")
    assert rate.quantized().value == Decimal("0.123457")
    assert rate.scaled(2).value == Decimal("0.2469134")


@pytest.mark.parametrize(
    ("amount", "weights"),
    [("1.00", [1, 2]), ("10.00", [1, 1, 1]), ("0.05", [3, 1, 1]), ("100.00", [7, 3, 5, 9]), ("0.01", [1, 1])],
)
def test_a_credit_is_split_as_the_mirror_image_of_the_same_charge(amount, weights):
    charge = allocate(Money(amount), weights)
    credit = allocate(Money("-" + amount), weights)
    assert [part.amount for part in credit] == [-part.amount for part in charge]
    assert sum(part.amount for part in credit) == -Decimal(amount)


@pytest.mark.parametrize(
    ("currency", "places", "formatted"),
    [
        ("KWD", 3, "1,234.567 KWD"),
        ("OMR", 3, "1,234.567 OMR"),
        ("USD", 2, "1,234.57 USD"),
        ("JPY", 0, "1,235 JPY"),
        ("KRW", 0, "1,235 KRW"),
    ],
)
def test_amounts_round_and_print_to_the_currency_minor_unit(currency, places, formatted):
    amount = Money("1234.5671", currency)
    assert Currency.of(currency).places == places
    assert amount.rounded().amount == Decimal("1234.5671").quantize(Decimal(1).scaleb(-places))
    assert amount.format() == formatted
