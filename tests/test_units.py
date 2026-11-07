"""Units and quantities."""

from decimal import Decimal

import pytest

from shunt.core.errors import DataError
from shunt.core.units import Dimension, Quantity, Unit, sum_quantities, to_decimal


def test_to_decimal_keeps_float_text_exact():
    assert to_decimal(0.1) == Decimal("0.1")


def test_to_decimal_refuses_booleans():
    with pytest.raises(DataError):
        to_decimal(True)


def test_to_decimal_refuses_empty_text():
    with pytest.raises(DataError):
        to_decimal("   ")


def test_unit_parses_symbols_and_names():
    assert Unit.parse("kWh") is Unit.KWH
    assert Unit.parse("KVARH") is Unit.KVARH
    assert Unit.parse("") is Unit.NONE


def test_unit_rejects_unknown():
    with pytest.raises(DataError):
        Unit.parse("furlongs")


def test_conversion_scales_within_a_dimension():
    assert Unit.MWH.convert_to(Unit.KWH, Decimal(2)) == Decimal(2000)
    assert Unit.WH.convert_to(Unit.KWH, Decimal(1500)) == Decimal("1.5")


def test_conversion_refuses_across_dimensions():
    with pytest.raises(DataError):
        Unit.KWH.convert_to(Unit.KW, Decimal(1))


def test_quantity_arithmetic_converts_the_right_operand():
    total = Quantity("1", Unit.MWH) + Quantity("500", Unit.KWH)
    assert total.unit is Unit.MWH
    assert total.value == Decimal("1.5")


def test_quantity_refuses_to_mix_dimensions():
    with pytest.raises(DataError):
        Quantity("1", Unit.KWH) + Quantity("1", Unit.KW)


def test_quantity_comparisons_use_the_shared_dimension():
    assert Quantity("1", Unit.MWH) > Quantity("999", Unit.KWH)
    assert Quantity("1", Unit.MWH) >= Quantity("1000", Unit.KWH)


def test_quantity_division_by_zero_is_an_error():
    with pytest.raises(DataError):
        Quantity("1") / 0


def test_energy_constructor_checks_the_dimension():
    with pytest.raises(DataError):
        Quantity.energy(1, Unit.KW)


def test_power_constructor_checks_the_dimension():
    with pytest.raises(DataError):
        Quantity.power(1, Unit.KWH)


def test_format_quantises_and_appends_the_symbol():
    assert Quantity("1.23456").format(2) == "1.23 kWh"
    assert Quantity("5", Unit.NONE).format(0) == "5"


def test_sum_quantities_starts_from_zero_in_the_named_unit():
    total = sum_quantities([Quantity("1", Unit.MWH), Quantity("500", Unit.KWH)], Unit.KWH)
    assert total == Quantity(Decimal("1500"), Unit.KWH)


def test_dimensions_are_distinct():
    assert Unit.KWH.dimension is Dimension.ENERGY
    assert Unit.KVA.dimension is Dimension.APPARENT_POWER
    assert Unit.KWH.is_energy and not Unit.KWH.is_power


@pytest.mark.parametrize(
    "value",
    ["NaN", "nan", "sNaN", "Infinity", "-inf", float("nan"), float("inf"), Decimal("NaN")],
)
def test_non_finite_numbers_are_refused_at_the_boundary(value):
    with pytest.raises(DataError, match="not a finite number"):
        to_decimal(value)


def test_finite_spellings_still_parse():
    assert to_decimal("1e3") == Decimal("1000")
    assert to_decimal(" -0 ") == 0
