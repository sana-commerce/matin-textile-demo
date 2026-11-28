"""Validation tests for append-only settlement reversal service."""
import unittest
from datetime import date
from uuid import uuid4
from sana_accounting.cash import CashTransaction, CashTransactionService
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


    def test_refund_amount_must_match_reversal_before_database(self):
        refund = CashTransaction(
            ledger_id=uuid4(), financial_account_id=uuid4(), counter_account_id=uuid4(),
            fiscal_period_id=uuid4(), direction="O", amount_minor=99, base_amount_minor=99,
            currency="IRR", effective_date=date(2026,11,28), description="Refund",
            idempotency_key="refund-1", counterparty_party_id=uuid4())
        service = SettlementReversalService(lambda: self.fail("DB must not be opened"))
        with self.assertRaises(SettlementReversalError):
            service.reverse_and_refund(
                ledger_id=refund.ledger_id, allocation_id=uuid4(), amount_minor=100,
                reason="refund", idempotency_key="reverse-1",
                refund_transaction=refund, cash_service=CashTransactionService(None))

if __name__ == "__main__":
    unittest.main()
