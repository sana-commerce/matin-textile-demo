"""Validation tests for append-only settlement reversal service."""
import unittest
from uuid import uuid4
from sana_accounting.reversals import SettlementReversalService, SettlementReversalError

class SettlementReversalValidationTests(unittest.TestCase):
    def test_invalid_amount_rejected_before_database(self):
        with self.assertRaises(SettlementReversalError):
            SettlementReversalService(None).reverse(
                ledger_id=uuid4(), allocation_id=uuid4(), amount_minor=0,
                reason="correction", idempotency_key="rev-1")

    def test_missing_reason_rejected(self):
        with self.assertRaises(SettlementReversalError):
            SettlementReversalService(None).reverse(
                ledger_id=uuid4(), allocation_id=uuid4(), amount_minor=10,
                reason=" ", idempotency_key="rev-2")

    def test_missing_idempotency_key_rejected(self):
        with self.assertRaises(SettlementReversalError):
            SettlementReversalService(None).reverse(
                ledger_id=uuid4(), allocation_id=uuid4(), amount_minor=10,
                reason="duplicate receipt", idempotency_key="")

if __name__ == "__main__":
    unittest.main()
