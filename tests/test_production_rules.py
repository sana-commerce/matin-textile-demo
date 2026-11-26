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



def test_minor_unit_allocation_is_exact_and_deterministic():
    from sana_core.production import allocate_minor_units

    shares = allocate_minor_units(100, {"roll-b": "1", "roll-a": "1", "roll-c": "1"})
    assert shares == {"roll-b": 33, "roll-a": 34, "roll-c": 33}
    assert sum(shares.values()) == 100


def test_minor_unit_allocation_handles_unequal_quantities_and_zero_cost():
    from sana_core.production import allocate_minor_units

    assert allocate_minor_units(10, {"small": "1", "large": "2"}) == {
        "small": 3, "large": 7,
    }
    assert allocate_minor_units(0, {"roll-1": "3", "roll-2": "2"}) == {
        "roll-1": 0, "roll-2": 0,
    }


def test_minor_unit_allocation_rejects_invalid_quantities():
    from sana_core.production import allocate_minor_units

    with pytest.raises(ProductionRuleError):
        allocate_minor_units(10, {"roll-1": "0"})
    with pytest.raises(ProductionRuleError):
        allocate_minor_units(-1, {"roll-1": "1"})
