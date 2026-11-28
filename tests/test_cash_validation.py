"""Validation tests for the cash/bank transaction service."""
import unittest
from datetime import date
from uuid import uuid4
from sana_accounting.cash import CashTransaction, CashTransactionError, CashTransactionService

class CashTransactionValidationTests(unittest.TestCase):
    def item(self, **changes):
        values = dict(
            ledger_id=uuid4(), financial_account_id=uuid4(), counter_account_id=uuid4(),
            fiscal_period_id=uuid4(), direction="I", amount_minor=12500,
            base_amount_minor=12500, currency="IRR", effective_date=date(2026, 11, 28),
            description="Customer receipt", idempotency_key="receipt-001")
        values.update(changes)
        return CashTransaction(**values)

    def test_invalid_direction_rejected_before_database(self):
        service = CashTransactionService(lambda: self.fail("DB must not be opened"))
        with self.assertRaises(CashTransactionError):
            service.record(self.item(direction="X"))

    def test_float_amount_rejected(self):
        service = CashTransactionService(lambda: self.fail("DB must not be opened"))
        with self.assertRaises(CashTransactionError):
            service.record(self.item(amount_minor=12.5))

    def test_zero_base_amount_rejected(self):
        service = CashTransactionService(lambda: self.fail("DB must not be opened"))
        with self.assertRaises(CashTransactionError):
            service.record(self.item(base_amount_minor=0))

    def test_missing_idempotency_key_rejected(self):
        service = CashTransactionService(lambda: self.fail("DB must not be opened"))
        with self.assertRaises(CashTransactionError):
            service.record(self.item(idempotency_key=""))

if __name__ == "__main__":
    unittest.main()
