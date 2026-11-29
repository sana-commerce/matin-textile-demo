import unittest

from sana_accounting.account_mappings import (
    AccountMappingError, CONTROL_MAPPINGS, LedgerAccountMappingService, MAPPING_CLASSES,
)


class LedgerAccountMappingValidationTests(unittest.TestCase):
    def test_known_mappings_have_expected_account_classes(self):
        self.assertEqual(MAPPING_CLASSES["accounts_receivable"], "asset")
        self.assertEqual(MAPPING_CLASSES["accounts_payable"], "liability")
        self.assertEqual(MAPPING_CLASSES["customer_advances"], "liability")
        self.assertIn("customer_advances", CONTROL_MAPPINGS)
        self.assertEqual(MAPPING_CLASSES["sales_revenue"], "income")
        self.assertEqual(MAPPING_CLASSES["purchase_expense"], "expense")

    def test_mapping_code_is_normalized_and_unknown_values_are_rejected(self):
        self.assertEqual(
            LedgerAccountMappingService._mapping_code("sales_revenue"),
            "sales_revenue",
        )
        with self.assertRaises(AccountMappingError):
            LedgerAccountMappingService._mapping_code("sales revenue")
        with self.assertRaises(AccountMappingError):
            LedgerAccountMappingService._mapping_code("")


if __name__ == "__main__":
    unittest.main()
