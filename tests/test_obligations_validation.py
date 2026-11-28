"""Unit validation tests for party obligations and cash settlements."""
import unittest
from datetime import date
from uuid import uuid4
from sana_accounting.obligations import Obligation, ObligationError, ObligationService, SettlementService

class ObligationValidationTests(unittest.TestCase):
    def test_invalid_direction_fails_before_database(self):
        item=Obligation(uuid4(),uuid4(),"unknown","invoice","x",date(2026,11,28),"IRR",100)
        service=ObligationService(lambda: self.fail("DB must not be opened"))
        with self.assertRaises(ObligationError):
            service.create(item)

    def test_float_amount_rejected(self):
        item=Obligation(uuid4(),uuid4(),"receivable","invoice","x",date(2026,11,28),"IRR",100.5)
        service=ObligationService(lambda: self.fail("DB must not be opened"))
        with self.assertRaises(ObligationError):
            service.create(item)

    def test_zero_amount_rejected(self):
        item=Obligation(uuid4(),uuid4(),"payable","purchase","x",date(2026,11,28),"IRR",0)
        service=ObligationService(lambda: self.fail("DB must not be opened"))
        with self.assertRaises(ObligationError):
            service.create(item)

    def test_settlement_amount_and_idempotency_validated(self):
        service=SettlementService(lambda: self.fail("DB must not be opened"))
        with self.assertRaises(ObligationError):
            service.allocate_cash(ledger_id=uuid4(),cash_transaction_id=uuid4(),
                obligation_id=uuid4(),allocated_minor=True,idempotency_key="x")
        with self.assertRaises(ObligationError):
            service.allocate_cash(ledger_id=uuid4(),cash_transaction_id=uuid4(),
                obligation_id=uuid4(),allocated_minor=10,idempotency_key="")

if __name__ == "__main__":
    unittest.main()
