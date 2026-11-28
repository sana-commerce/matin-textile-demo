"""Tests for atomic cash movement and obligation settlement workflow."""
import unittest
from datetime import date
from uuid import uuid4

from sana_accounting.cash import CashTransaction
from sana_accounting.settlement_workflow import SettlementWorkflow


class CashFake:
    def __init__(self):
        self.connection = None
        self.item = None
    def record(self, item, *, connection=None):
        self.item, self.connection = item, connection
        return uuid4(), uuid4()


class SettlementFake:
    def __init__(self):
        self.connection = None
        self.kwargs = None
    def allocate_cash(self, **kwargs):
        self.connection = kwargs["connection"]
        self.kwargs = kwargs
        return uuid4()


class SettlementWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.transaction = CashTransaction(
            ledger_id=uuid4(), financial_account_id=uuid4(), counter_account_id=uuid4(),
            fiscal_period_id=uuid4(), direction="I", amount_minor=1000,
            base_amount_minor=1000, currency="IRR", effective_date=date(2026, 11, 28),
            description="Customer payment", idempotency_key="cash:1",
            counterparty_party_id=uuid4(),
        )

    def test_cash_and_allocation_share_exact_caller_connection(self):
        cash, settlements, connection = CashFake(), SettlementFake(), object()
        workflow = SettlementWorkflow(cash, settlements)
        cash_id, journal_id, allocation_id = workflow.record_and_allocate(
            transaction=self.transaction, obligation_id=uuid4(), allocated_minor=700,
            allocation_idempotency_key="allocation:1", connection=connection,
        )
        self.assertIs(cash.connection, connection)
        self.assertIs(settlements.connection, connection)
        self.assertEqual(settlements.kwargs["cash_transaction_id"], cash_id)
        self.assertEqual((cash_id, journal_id, allocation_id)[0], cash_id)

    def test_allocation_cannot_exceed_cash_movement_before_writes(self):
        cash, settlements = CashFake(), SettlementFake()
        workflow = SettlementWorkflow(cash, settlements)
        with self.assertRaises(ValueError):
            workflow.record_and_allocate(
                transaction=self.transaction, obligation_id=uuid4(), allocated_minor=1001,
                allocation_idempotency_key="allocation:2", connection=object(),
            )
        self.assertIsNone(cash.item)
        self.assertIsNone(settlements.kwargs)

    def test_caller_connection_is_mandatory(self):
        workflow = SettlementWorkflow(CashFake(), SettlementFake())
        with self.assertRaises(ValueError):
            workflow.record_and_allocate(
                transaction=self.transaction, obligation_id=uuid4(), allocated_minor=500,
                allocation_idempotency_key="allocation:3", connection=None,
            )


if __name__ == "__main__":
    unittest.main()
