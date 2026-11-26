import pytest
from decimal import Decimal
from sana_core.inventory import InventoryRuleError, _quantity


def test_meterage_precision_is_three_decimal_places():
    assert _quantity("12.3456") == Decimal("12.346")


def test_zero_is_rejected():
    with pytest.raises(InventoryRuleError):
        _quantity("0")


def test_negative_is_rejected():
    with pytest.raises(InventoryRuleError):
        _quantity("-1")


def test_non_numeric_is_rejected():
    with pytest.raises(InventoryRuleError):
        _quantity("twelve")


def test_quantity_below_precision_is_rejected():
    with pytest.raises(InventoryRuleError):
        _quantity("0.0001")


def test_infinite_is_rejected():
    with pytest.raises(InventoryRuleError):
        _quantity("Infinity")
