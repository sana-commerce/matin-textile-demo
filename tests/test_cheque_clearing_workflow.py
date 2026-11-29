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
        self.calls = []

    def allocate_cash(self, **kwargs):
        self.kwargs = kwargs
        self.calls.append(kwargs)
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


    def test_split_clearing_allocates_one_bank_receipt_across_two_invoices(self):
        invoice_a, invoice_b = uuid4(), uuid4()
        conn = FakeConnection([
            (self.ledger,), ("open", "IRR"),
            (self.ledger, 10000, "IRR", "deposited", "bank", self.received_from, self.bank_account),
            (self.counter_account,),
            (self.ledger, self.received_from, "receivable", "IRR", 7000, 0, "open", "IRR", 7000),
            (self.ledger, self.received_from, "receivable", "IRR", 5000, 0, "open", "IRR", 5000),
        ])
        result = self.workflow.clear_deposited_cheque_split(
            cheque_id=self.cheque, bank_financial_account_id=self.bank_account,
            receivables_control_account_id=self.counter_account, fiscal_period_id=self.period,
            allocations=((invoice_a, 6000, "split:a"), (invoice_b, 4000, "split:b")),
            base_amount_minor=10000, effective_date=date(2026, 11, 29),
            cash_idempotency_key="split-cash:1", connection=conn, created_by=self.actor,
        )
        self.assertEqual(result[0:2], self.cash.ids)
        self.assertEqual(len(result[2]), 2)
        self.assertEqual(self.cash.item.amount_minor, 10000)
        self.assertEqual(self.cash.item.counter_account_id, self.counter_account)
        self.assertEqual(len(self.settlements.calls), 2)
        self.assertEqual([x["allocated_minor"] for x in self.settlements.calls], [6000, 4000])
        self.assertTrue(all(x["cash_transaction_id"] == self.cash.ids[0] for x in self.settlements.calls))
        self.assertEqual(self.treasury.kwargs["event_type"], "cleared")

    def test_split_clearing_records_residual_as_advance_without_second_cash_receipt(self):
        invoice_a, advance_id = uuid4(), uuid4()
        conn = FakeConnection([
            (self.ledger,), ("open", "IRR"),
            (self.ledger, 10000, "IRR", "deposited", "bank", self.received_from, self.bank_account),
            (self.counter_account,), (uuid4(),),
            (self.ledger, self.received_from, "receivable", "IRR", 7000, 0, "open", "IRR", 7000),
            None, (advance_id,),
        ])
        result = self.workflow.clear_deposited_cheque_split(
            cheque_id=self.cheque, bank_financial_account_id=self.bank_account,
            receivables_control_account_id=self.counter_account, fiscal_period_id=self.period,
            allocations=((invoice_a, 7000, "split:advance"),),
            base_amount_minor=10000, effective_date=date(2026, 11, 29),
            cash_idempotency_key="split-cash:advance", advance_idempotency_key="split-advance:1",
            connection=conn, created_by=self.actor,
        )
        self.assertEqual(result[3], advance_id)
        self.assertEqual(self.cash.item.amount_minor, 10000)
        self.assertEqual(len(self.settlements.calls), 1)
        self.assertEqual(self.settlements.calls[0]["allocated_minor"], 7000)
        self.assertEqual(self.cash.item.counter_account_splits[0],
                         (self.counter_account, 7000, 7000, self.received_from))
        self.assertEqual(self.cash.item.counter_account_splits[1][1:],
                         (3000, 3000, self.received_from))
        self.assertEqual(self.treasury.kwargs["event_type"], "cleared")
        insert_sql = [sql for sql, _ in conn.fake_cursor.statements if "INSERT INTO sana_customer_advance" in sql]
        self.assertEqual(len(insert_sql), 1)

    def test_split_clearing_rejects_unallocated_residual_before_cash_posting(self):
        invoice_a = uuid4()
        conn = FakeConnection([
            (self.ledger,), ("open", "IRR"),
            (self.ledger, 10000, "IRR", "deposited", "bank", self.received_from, self.bank_account),
        ])
        with self.assertRaises(ChequeClearingError):
            self.workflow.clear_deposited_cheque_split(
                cheque_id=self.cheque, bank_financial_account_id=self.bank_account,
                receivables_control_account_id=self.counter_account, fiscal_period_id=self.period,
                allocations=((invoice_a, 7500, "split:partial"),),
                base_amount_minor=10000, effective_date=date(2026, 11, 29),
                cash_idempotency_key="split-cash:partial", connection=conn,
            )
        self.assertIsNone(self.cash.item)

    def test_split_clearing_requires_the_ledger_receivables_control_mapping(self):
        invoice_a = uuid4()
        conn = FakeConnection([
            (self.ledger,), ("open", "IRR"),
            (self.ledger, 10000, "IRR", "deposited", "bank", self.received_from, self.bank_account),
            (uuid4(),),
        ])
        with self.assertRaises(ChequeClearingError):
            self.workflow.clear_deposited_cheque_split(
                cheque_id=self.cheque, bank_financial_account_id=self.bank_account,
                receivables_control_account_id=self.counter_account, fiscal_period_id=self.period,
                allocations=((invoice_a, 10000, "split:wrong-ar"),),
                base_amount_minor=10000, effective_date=date(2026, 11, 29),
                cash_idempotency_key="split-cash:wrong-ar", connection=conn,
            )
        self.assertIsNone(self.cash.item)

    def test_split_clearing_rejects_invoice_for_another_customer(self):
        invoice_a = uuid4()
        conn = FakeConnection([
            (self.ledger,), ("open", "IRR"),
            (self.ledger, 10000, "IRR", "deposited", "bank", self.received_from, self.bank_account),
            (self.counter_account,),
            (self.ledger, uuid4(), "receivable", "IRR", 10000, 0, "open", "IRR", 10000),
        ])
        with self.assertRaises(ChequeClearingError):
            self.workflow.clear_deposited_cheque_split(
                cheque_id=self.cheque, bank_financial_account_id=self.bank_account,
                receivables_control_account_id=self.counter_account, fiscal_period_id=self.period,
                allocations=((invoice_a, 10000, "split:wrong-party"),),
                base_amount_minor=10000, effective_date=date(2026, 11, 29),
                cash_idempotency_key="split-cash:wrong-party", connection=conn,
            )
        self.assertIsNone(self.cash.item)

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
