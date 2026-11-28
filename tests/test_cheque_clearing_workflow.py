import unittest
from datetime import date
from uuid import uuid4

from sana_accounting.cheque_clearing_workflow import (
    ChequeClearingError, ChequeClearingWorkflow,
)


class FakeCursor:
    def __init__(self, rows):
        self.rows = list(rows)
        self.statements = []

    def execute(self, sql, params=None):
        self.statements.append((sql, params))

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None


class FakeConnection:
    def __init__(self, rows):
        self.fake_cursor = FakeCursor(rows)

    def cursor(self):
        return self.fake_cursor


class FakeCash:
    def __init__(self):
        self.item = None
        self.connection = None
        self.ids = (uuid4(), uuid4())

    def record(self, item, *, connection=None):
        self.item, self.connection = item, connection
        return self.ids


class FakeSettlements:
    def __init__(self):
        self.kwargs = None

    def allocate_cash(self, **kwargs):
        self.kwargs = kwargs
        return uuid4()


class FakeTreasury:
    def __init__(self):
        self.kwargs = None

    def change_custody(self, **kwargs):
        self.kwargs = kwargs


class ChequeClearingWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.ledger, self.cheque, self.obligation = uuid4(), uuid4(), uuid4()
        self.bank_account, self.counter_account = uuid4(), uuid4()
        self.period, self.received_from, self.actor = uuid4(), uuid4(), uuid4()
        self.cash, self.settlements, self.treasury = FakeCash(), FakeSettlements(), FakeTreasury()
        self.workflow = ChequeClearingWorkflow(self.cash, self.settlements, self.treasury)

    def connection(self, status="deposited", direction="receivable"):
        return FakeConnection([
            (self.ledger,),
            ("open",),
            (self.ledger, 10000, "IRR", status, "bank", self.received_from, self.bank_account),
            (self.ledger, "IRR", direction, "open"),
        ])

    def run_clear(self, connection):
        return self.workflow.clear_deposited_cheque(
            cheque_id=self.cheque, bank_financial_account_id=self.bank_account,
            counter_account_id=self.counter_account, fiscal_period_id=self.period,
            obligation_id=self.obligation, allocated_minor=10000, base_amount_minor=10000,
            effective_date=date(2026, 11, 29), cash_idempotency_key="cheque-cash:1",
            allocation_idempotency_key="cheque-allocation:1", connection=connection,
            created_by=self.actor,
        )

    def test_clearing_posts_full_bank_receipt_and_fully_allocates_receivable(self):
        conn = self.connection()
        cash_id, journal_id, allocation_id = self.run_clear(conn)
        self.assertEqual((cash_id, journal_id), self.cash.ids)
        self.assertEqual(self.cash.item.amount_minor, 10000)
        self.assertEqual(self.cash.item.direction, "I")
        self.assertEqual(self.cash.item.source_type, "cheque_clearing")
        self.assertEqual(self.cash.item.source_id, self.cheque)
        self.assertEqual(self.settlements.kwargs["allocated_minor"], 10000)
        self.assertIs(self.cash.connection, conn)
        self.assertIs(self.settlements.kwargs["connection"], conn)
        self.assertEqual(self.treasury.kwargs["event_type"], "cleared")
        self.assertEqual(self.treasury.kwargs["reference_no"], str(cash_id))


    def test_partial_allocation_is_rejected_before_cash_posting(self):
        conn = self.connection()
        with self.assertRaises(ChequeClearingError):
            self.workflow.clear_deposited_cheque(
                cheque_id=self.cheque, bank_financial_account_id=self.bank_account,
                counter_account_id=self.counter_account, fiscal_period_id=self.period,
                obligation_id=self.obligation, allocated_minor=7500, base_amount_minor=10000,
                effective_date=date(2026, 11, 29), cash_idempotency_key="cheque-cash:partial",
                allocation_idempotency_key="cheque-allocation:partial", connection=conn,
                created_by=self.actor,
            )
        self.assertIsNone(self.cash.item)

    def test_replay_of_already_cleared_cheque_requires_matching_bank_receipt(self):
        conn = self.connection(status="cleared")
        conn.fake_cursor.rows.append((self.cash.ids[0],))
        conn.fake_cursor.rows.append((uuid4(), self.cash.ids[0], self.obligation, 10000))
        self.run_clear(conn)
        self.assertIsNone(self.treasury.kwargs)
        self.assertEqual(self.cash.item.source_id, self.cheque)

    def test_already_cleared_without_matching_cash_receipt_is_rejected(self):
        conn = self.connection(status="cleared")
        conn.fake_cursor.rows.append(None)
        with self.assertRaises(ChequeClearingError):
            self.run_clear(conn)
        self.assertIsNone(self.cash.item)


    def test_already_cleared_without_matching_allocation_is_rejected(self):
        conn = self.connection(status="cleared")
        conn.fake_cursor.rows.append((self.cash.ids[0],))
        conn.fake_cursor.rows.append(None)
        with self.assertRaises(ChequeClearingError):
            self.run_clear(conn)
        self.assertIsNone(self.cash.item)

    def test_payable_cannot_be_settled_by_customer_cheque_clearing(self):
        conn = self.connection(direction="payable")
        with self.assertRaises(ChequeClearingError):
            self.run_clear(conn)
        self.assertIsNone(self.cash.item)

    def test_wrong_currency_or_ledger_is_rejected_before_posting(self):
        conn = FakeConnection([
            (self.ledger,), ("open",),
            (self.ledger, 10000, "USD", "deposited", "bank", self.received_from, self.bank_account),
            (self.ledger, "IRR", "receivable", "open"),
        ])
        with self.assertRaises(ChequeClearingError):
            self.run_clear(conn)
        self.assertIsNone(self.cash.item)


    def test_clearing_must_use_the_same_bank_account_as_deposit(self):
        conn = FakeConnection([
            (self.ledger,), ("open",),
            (self.ledger, 10000, "IRR", "deposited", "bank", self.received_from, uuid4()),
        ])
        with self.assertRaises(ChequeClearingError):
            self.run_clear(conn)
        self.assertIsNone(self.cash.item)

    def test_missing_connection_is_rejected(self):
        with self.assertRaises(ChequeClearingError):
            self.workflow.clear_deposited_cheque(
                cheque_id=self.cheque, bank_financial_account_id=self.bank_account,
                counter_account_id=self.counter_account, fiscal_period_id=self.period,
                obligation_id=self.obligation, allocated_minor=500, base_amount_minor=500,
                effective_date=date(2026, 11, 29), cash_idempotency_key="cash",
                allocation_idempotency_key="allocation", connection=None,
            )


if __name__ == "__main__":
    unittest.main()
