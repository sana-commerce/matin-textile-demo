import unittest
from decimal import Decimal
from sana_core.inventory import InventoryRuleError, _quantity


class InventoryQuantityTests(unittest.TestCase):
    def test_meterage_precision_is_three_decimal_places(self):
        self.assertEqual(_quantity("12.3456"), Decimal("12.346"))

    def test_zero_is_rejected(self):
        with self.assertRaises(InventoryRuleError):
            _quantity("0")

    def test_negative_is_rejected(self):
        with self.assertRaises(InventoryRuleError):
            _quantity("-1")

    def test_non_numeric_is_rejected(self):
        with self.assertRaises(InventoryRuleError):
            _quantity("twelve")

    def test_quantity_below_precision_is_rejected(self):\n        with self.assertRaises(InventoryRuleError):\n            _quantity("0.0001")\n\n    def test_infinite_is_rejected(self):
        with self.assertRaises(InventoryRuleError):
            _quantity("Infinity")


if __name__ == "__main__":
    unittest.main()
