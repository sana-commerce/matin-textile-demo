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

    def test_receipt_counter_account_splits_must_equal_full_receipt(self):
        service = CashTransactionService(lambda: self.fail("DB must not be opened"))
        item = self.item(counter_account_splits=((uuid4(), 9000, 9000, uuid4()),))
        with self.assertRaises(CashTransactionError):
            service.record(item)

    def test_counter_account_splits_are_receipt_only(self):
        service = CashTransactionService(lambda: self.fail("DB must not be opened"))
        item = self.item(direction="O", counter_account_splits=((uuid4(), 12500, 12500, None),))
        with self.assertRaises(CashTransactionError):
            service.record(item)

    def test_explicit_exchange_rate_must_be_positive_and_finite(self):
        service = CashTransactionService(lambda: self.fail("DB must not be opened"))
        for rate in ("0", "-1", "NaN", "Infinity", 1.25):
            with self.subTest(rate=rate), self.assertRaises(CashTransactionError):
                service.record(self.item(currency="EUR", exchange_rate=rate))


if __name__ == "__main__":
    unittest.main()
