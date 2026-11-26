import pytest
from decimal import Decimal
from sana_core.sales import SalesRuleError, calculate_line_total, _qty


def test_line_total_supports_fractional_meterage():
    assert calculate_line_total("12.500", 12500) == 156250


def test_line_total_rounds_minor_units_half_up():
    assert calculate_line_total("0.001", 500) == 1


def test_negative_price_is_rejected():
    with pytest.raises(SalesRuleError):
        calculate_line_total("2", -1)


def test_zero_quantity_is_rejected():
    with pytest.raises(SalesRuleError):
        _qty("0")


def test_quantity_precision_is_three_decimals():
    assert _qty("1.2344") == Decimal("1.234")
