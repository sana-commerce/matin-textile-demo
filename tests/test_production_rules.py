import pytest
from decimal import Decimal
from sana_core.production import ProductionRuleError, validate_operation_quantities, _qty


def test_operation_yield_and_waste_cannot_exceed_input():
    incoming, output, waste = validate_operation_quantities("100", "92.5", "7.5")
    assert incoming == Decimal("100.000")
    assert output == Decimal("92.500")
    assert waste == Decimal("7.500")


def test_operation_cannot_create_more_output_than_input():
    with pytest.raises(ProductionRuleError):
        validate_operation_quantities("100", "101", "0")


def test_negative_waste_is_rejected():
    with pytest.raises(ProductionRuleError):
        validate_operation_quantities("100", "95", "-1")


def test_zero_output_is_rejected():
    with pytest.raises(ProductionRuleError):
        validate_operation_quantities("100", "0", "1")


def test_quantity_rounds_to_millimeter_precision():
    assert _qty("1.2344") == Decimal("1.234")
