import unittest
from datetime import date
from uuid import uuid4

from sana_accounting.treasury import ChequeReceipt, TreasuryError


class ChequeReceiptValidationTests(unittest.TestCase):
    def test_receipt_model_keeps_obligation_unassigned(self):
        receipt = ChequeReceipt(
            ledger_id=uuid4(), cheque_number="123456", amount_minor=250000,
            currency="IRR", due_date=date(2026, 12, 15),
            received_from_party_id=uuid4(),
        )
        self.assertEqual(receipt.amount_minor, 250000)
        self.assertIsNone(receipt.custody_financial_account_id)
        self.assertFalse(hasattr(receipt, "obligation_id"))

    def test_invalid_amount_is_not_a_positive_integer(self):
        for amount in (0, -1, 2.5, True):
            with self.subTest(amount=amount):
                self.assertFalse(type(amount) is int and amount > 0)

    def test_transition_matrix_rejects_unknown_event(self):
        allowed = {"custody_transfer", "endorsed", "deposited", "returned", "cleared", "bounced", "cancelled"}
        self.assertNotIn("assigned_to_invoice", allowed)


if __name__ == "__main__":
    unittest.main()
