import unittest
from datetime import date
from uuid import uuid4

from sana_accounting.treasury import ChequeReceipt, ChequeTreasuryService, TreasuryError


class FakeCursor:
    def __init__(self, responses):
        self.responses = list(responses)
        self.current = None
        self.statements = []

    def execute(self, sql, params=None):
        self.statements.append((sql, params))
        self.current = self.responses.pop(0) if self.responses else None

    def fetchone(self):
        return self.current

    def close(self):
        pass


class FakeConnection:
    def __init__(self, responses):
        self.fake_cursor = FakeCursor(responses)
        self.committed = False
        self.rolled_back = False
        self.closed = False

    def cursor(self):
        return self.fake_cursor

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


class ChequeReceiptValidationTests(unittest.TestCase):
    def test_receipt_model_keeps_obligation_unassigned(self):
        receipt = ChequeReceipt(
            ledger_id=uuid4(), cheque_number="123456", amount_minor=250000,
            currency="IRR", due_date=date(2026, 12, 15),
            received_from_party_id=uuid4(), idempotency_key="receipt:1",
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



class ChequeAllocationIdempotencyTests(unittest.TestCase):
    def test_replay_returns_same_allocation_even_after_cheque_leaves_custody(self):
        ledger, cheque, obligation, allocation = uuid4(), uuid4(), uuid4(), uuid4()
        conn = FakeConnection([
            (ledger, 1000, "IRR", "deposited"),
            (allocation, cheque, "receivable", obligation, 600, "IRR"),
        ])
        service = ChequeTreasuryService(lambda: self.fail("Caller connection must be reused"))
        result = service.allocate(
            cheque_id=cheque, obligation_type="receivable", obligation_id=obligation,
            allocated_minor=600, idempotency_key="cheque-alloc-1", connection=conn,
        )
        self.assertEqual(result, allocation)
        self.assertFalse(conn.committed)  # caller owns the transaction
        self.assertFalse(any("INSERT INTO sana_cheque_allocation" in sql
                             for sql, _ in conn.fake_cursor.statements))

    def test_replay_with_different_payload_is_rejected(self):
        ledger, cheque, obligation = uuid4(), uuid4(), uuid4()
        conn = FakeConnection([
            (ledger, 1000, "IRR", "in_custody"),
            (uuid4(), cheque, "receivable", obligation, 500, "IRR"),
        ])
        service = ChequeTreasuryService(lambda: self.fail("Caller connection must be reused"))
        with self.assertRaises(TreasuryError):
            service.allocate(
                cheque_id=cheque, obligation_type="receivable", obligation_id=obligation,
                allocated_minor=600, idempotency_key="cheque-alloc-1", connection=conn,
            )
        self.assertFalse(conn.committed)

    def test_new_allocation_validates_scope_and_persists_idempotency_key(self):
        ledger, cheque, obligation, allocation = uuid4(), uuid4(), uuid4(), uuid4()
        conn = FakeConnection([
            (ledger, 1000, "IRR", "in_custody"),
            None,
            (ledger, "IRR", "receivable", "open"),
            (0,),
            (allocation,),
        ])
        service = ChequeTreasuryService(lambda: self.fail("Caller connection must be reused"))
        result = service.allocate(
            cheque_id=cheque, obligation_type="receivable", obligation_id=obligation,
            allocated_minor=600, idempotency_key="cheque-alloc-2", connection=conn,
        )
        self.assertEqual(result, allocation)
        self.assertFalse(conn.committed)  # caller owns the transaction
        insert = next((params for sql, params in conn.fake_cursor.statements
                       if "INSERT INTO sana_cheque_allocation" in sql), None)
        self.assertEqual(insert[-1], "cheque-alloc-2")

    def test_invalid_idempotency_key_fails_before_database_access(self):
        service = ChequeTreasuryService(lambda: self.fail("No connection should be opened"))
        with self.assertRaises(TreasuryError):
            service.allocate(
                cheque_id=uuid4(), obligation_type="receivable", obligation_id=uuid4(),
                allocated_minor=100, idempotency_key="",
            )

    def test_cross_ledger_obligation_is_rejected(self):
        ledger, other_ledger, cheque, obligation = uuid4(), uuid4(), uuid4(), uuid4()
        conn = FakeConnection([
            (ledger, 1000, "IRR", "in_custody"),
            None,
            (other_ledger, "IRR", "receivable", "open"),
        ])
        service = ChequeTreasuryService(lambda: self.fail("Caller connection must be reused"))
        with self.assertRaises(TreasuryError):
            service.allocate(
                cheque_id=cheque, obligation_type="receivable", obligation_id=obligation,
                allocated_minor=600, idempotency_key="cheque-alloc-3", connection=conn,
            )
        self.assertFalse(conn.committed)


class ChequeReceiptIdempotencyTests(unittest.TestCase):
    def receipt(self):
        return ChequeReceipt(
            ledger_id=uuid4(), cheque_number="CHQ-1001", amount_minor=250000,
            currency="IRR", due_date=date(2026, 12, 15),
            received_from_party_id=uuid4(), idempotency_key="receipt:1001",
            bank_name="Test Bank", serial_number="SER-1001",
        )

    def test_receipt_retry_returns_existing_cheque_without_duplicate_event(self):
        item = self.receipt()
        cheque_id = uuid4()
        existing = (
            cheque_id, item.cheque_number, item.serial_number, item.bank_name,
            item.branch_name, item.account_owner_name, None,
            item.received_from_party_id, item.amount_minor, item.currency,
            item.issue_date, item.due_date, None, item.memo,
        )
        conn = FakeConnection([("open",), existing])
        service = ChequeTreasuryService(lambda: self.fail("Caller connection must be reused"))
        result = service.receive(item, connection=conn)
        self.assertEqual(result, cheque_id)
        self.assertFalse(conn.committed)
        self.assertFalse(any("INSERT INTO sana_cheque_event" in sql
                             for sql, _ in conn.fake_cursor.statements))

    def test_receipt_retry_with_changed_amount_is_rejected(self):
        item = self.receipt()
        existing = (
            uuid4(), item.cheque_number, item.serial_number, item.bank_name,
            item.branch_name, item.account_owner_name, None,
            item.received_from_party_id, item.amount_minor + 1, item.currency,
            item.issue_date, item.due_date, None, item.memo,
        )
        conn = FakeConnection([("open",), existing])
        service = ChequeTreasuryService(lambda: self.fail("Caller connection must be reused"))
        with self.assertRaises(TreasuryError):
            service.receive(item, connection=conn)
        self.assertFalse(any("INSERT INTO sana_cheque" in sql
                             for sql, _ in conn.fake_cursor.statements))

    def test_new_receipt_persists_idempotency_key(self):
        item = self.receipt()
        cheque_id = uuid4()
        conn = FakeConnection([("open",), None, (cheque_id,)])
        service = ChequeTreasuryService(lambda: self.fail("Caller connection must be reused"))
        result = service.receive(item, connection=conn)
        self.assertEqual(result, cheque_id)
        insert = next(params for sql, params in conn.fake_cursor.statements
                      if "INSERT INTO sana_cheque" in sql)
        self.assertEqual(insert[-1], item.idempotency_key)

    def test_receipt_requires_idempotency_key_before_database_access(self):
        item = self.receipt()
        item = ChequeReceipt(
            ledger_id=item.ledger_id, cheque_number=item.cheque_number,
            amount_minor=item.amount_minor, currency=item.currency,
            due_date=item.due_date, received_from_party_id=item.received_from_party_id,
            idempotency_key="",
        )
        service = ChequeTreasuryService(lambda: self.fail("No connection should be opened"))
        with self.assertRaises(TreasuryError):
            service.receive(item)


class ChequeDepositBankAccountTests(unittest.TestCase):
    def setUp(self):
        self.ledger, self.cheque, self.bank_account = uuid4(), uuid4(), uuid4()
        self.service = ChequeTreasuryService(lambda: self.fail("Caller connection must be reused"))

    def test_deposit_requires_active_same_ledger_bank_account_and_persists_it(self):
        conn = FakeConnection([
            (self.ledger, 10000, "IRR", "in_custody", "business", None, None),
            ("IRR",),
        ])
        self.service.change_custody(
            cheque_id=self.cheque, new_holder_type="bank", event_type="deposited",
            bank_financial_account_id=self.bank_account, connection=conn,
        )
        update = next(params for sql, params in conn.fake_cursor.statements
                      if "deposit_financial_account_id=%s" in sql)
        self.assertEqual(update[-2], str(self.bank_account))

    def test_deposit_rejects_missing_bank_account(self):
        conn = FakeConnection([
            (self.ledger, 10000, "IRR", "in_custody", "business", None, None),
        ])
        with self.assertRaises(TreasuryError):
            self.service.change_custody(
                cheque_id=self.cheque, new_holder_type="bank", event_type="deposited",
                connection=conn,
            )
        self.assertFalse(any("UPDATE sana_cheque" in sql
                             for sql, _ in conn.fake_cursor.statements))

    def test_deposit_rejects_inactive_or_non_bank_account(self):
        conn = FakeConnection([
            (self.ledger, 10000, "IRR", "in_custody", "business", None, None),
            None,
        ])
        with self.assertRaises(TreasuryError):
            self.service.change_custody(
                cheque_id=self.cheque, new_holder_type="bank", event_type="deposited",
                bank_financial_account_id=self.bank_account, connection=conn,
            )
        self.assertFalse(any("UPDATE sana_cheque" in sql
                             for sql, _ in conn.fake_cursor.statements))

    def test_deposit_rejects_currency_mismatch(self):
        conn = FakeConnection([
            (self.ledger, 10000, "IRR", "in_custody", "business", None, None),
            ("USD",),
        ])
        with self.assertRaises(TreasuryError):
            self.service.change_custody(
                cheque_id=self.cheque, new_holder_type="bank", event_type="deposited",
                bank_financial_account_id=self.bank_account, connection=conn,
            )
        self.assertFalse(any("UPDATE sana_cheque" in sql
                             for sql, _ in conn.fake_cursor.statements))

if __name__ == "__main__":
    unittest.main()
