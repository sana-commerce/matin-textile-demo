import unittest
from datetime import date
from uuid import uuid4

from sana_accounting.account_mappings import AccountMappingError
from sana_accounting.customer_advances import (
    CustomerAdvanceError, CustomerAdvanceReceipt, CustomerAdvanceService,
)


class Cursor:
    def __init__(self, rows):
        self.rows = list(rows)
        self.current = None
        self.statements = []

    def execute(self, sql, params=None):
        self.statements.append((sql, params))
        self.current = self.rows.pop(0) if self.rows else None

    def fetchone(self):
        return self.current


class Connection:
    def __init__(self, rows):
        self.cur = Cursor(rows)
        self.committed = False
        self.rolled_back = False
    def cursor(self): return self.cur
    def commit(self): self.committed = True
    def rollback(self): self.rolled_back = True
    def close(self): pass


class Mapping:
    def __init__(self, account=None, error=None):
        self.account, self.error = account or uuid4(), error
    def get_mapping(self, **kwargs):
        if self.error: raise self.error
        self.request = kwargs
        return self.account
    def get_required_mappings(self, **kwargs):
        if self.error: raise self.error
        self.request = kwargs
        return {"customer_advances": self.account, "accounts_receivable": uuid4()}


class Journals:
    def __init__(self):
        self.kwargs = None
    def post(self, **kwargs):
        self.kwargs = kwargs
        return uuid4()


class Cash:
    def __init__(self, result=None):
        self.result = result or (uuid4(), uuid4())
        self.item = None
    def record(self, item, connection=None):
        self.item = item
        return self.result


class CustomerAdvanceTests(unittest.TestCase):
    def setUp(self):
        self.ledger, self.party, self.bank, self.period, self.business = uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
        self.receipt = CustomerAdvanceReceipt(
            ledger_id=self.ledger, party_id=self.party,
            financial_account_id=self.bank, fiscal_period_id=self.period,
            amount_minor=10000, base_amount_minor=10000, currency="IRR",
            effective_date=date(2026, 11, 29), idempotency_key="advance:one",
            description="Customer advance receipt",
        )

    def test_receipt_posts_to_mapped_liability_and_persists_party_subledger(self):
        advance_id, cash_id, journal_id = uuid4(), uuid4(), uuid4()
        conn = Connection([
            ("open", date(2026, 3, 21), date(2027, 3, 20)),
            ("open", "IRR", self.business), (self.business, True), None, (advance_id,),
        ])
        mapping, cash = Mapping(), Cash((cash_id, journal_id))
        service = CustomerAdvanceService(lambda: self.fail("caller connection required"), cash, mapping)
        result = service.receive(self.receipt, connection=conn)
        self.assertEqual(result, (advance_id, cash_id))
        self.assertEqual(cash.item.counter_account_id, mapping.account)
        self.assertEqual(cash.item.counterparty_party_id, self.party)
        self.assertEqual(cash.item.direction, "I")
        self.assertEqual(cash.item.source_type, "customer_advance_receipt")
        self.assertEqual(mapping.request["mapping_code"], "customer_advances")
        insert = next(params for sql, params in conn.cur.statements
                      if "INSERT INTO sana_customer_advance" in sql)
        self.assertEqual(insert[1], str(self.party))
        self.assertEqual(insert[2], str(cash_id))
        self.assertEqual(insert[3], str(journal_id))
        self.assertEqual(insert[5], self.receipt.amount_minor)
        self.assertEqual(insert[16], self.receipt.base_amount_minor)
        self.assertFalse(conn.committed)

    def test_foreign_currency_receipt_requires_approved_rate_and_exact_base_conversion(self):
        rate_id = uuid4()
        advance_id, cash_id, journal_id = uuid4(), uuid4(), uuid4()
        item = CustomerAdvanceReceipt(
            ledger_id=self.ledger, party_id=self.party,
            financial_account_id=self.bank, fiscal_period_id=self.period,
            amount_minor=10000, base_amount_minor=4200, currency="USD",
            effective_date=date(2026, 11, 29), idempotency_key="advance:usd",
            description="USD customer advance", exchange_rate_id=rate_id,
        )
        conn = Connection([
            ("open", date(2026, 3, 21), date(2027, 3, 20)),
            ("open", "IRR", self.business),
            (2, 0, True, "42"),
            (self.business, True),
            None,
            (advance_id,),
        ])
        cash = Cash((cash_id, journal_id))
        service = CustomerAdvanceService(lambda: self.fail("caller connection required"),
                                         cash, Mapping())
        self.assertEqual(service.receive(item, connection=conn), (advance_id, cash_id))
        self.assertEqual(cash.item.exchange_rate, "42.000000000000")
        insert = next(params for sql, params in conn.cur.statements
                      if "INSERT INTO sana_customer_advance" in sql)
        self.assertEqual(insert[11], str(rate_id))
        self.assertEqual(insert[12], "42.000000000000")
        self.assertEqual(insert[13], "ROUND_HALF_UP")
        self.assertEqual(insert[14], 2)
        self.assertEqual(insert[15], 0)
        self.assertEqual(insert[16], item.base_amount_minor)

    def test_foreign_currency_receipt_rejects_unapproved_rate(self):
        item = CustomerAdvanceReceipt(
            ledger_id=self.ledger, party_id=self.party,
            financial_account_id=self.bank, fiscal_period_id=self.period,
            amount_minor=10000, base_amount_minor=420000, currency="USD",
            effective_date=date(2026, 11, 29), idempotency_key="advance:usd-bad",
            description="USD customer advance", exchange_rate_id=uuid4(),
        )
        conn = Connection([("open", date(2026, 3, 21), date(2027, 3, 20)),
            ("open", "IRR", self.business), (2, 0, True, None)])
        cash = Cash()
        service = CustomerAdvanceService(lambda: self.fail("caller connection required"),
                                         cash, Mapping())
        with self.assertRaises(CustomerAdvanceError):
            service.receive(item, connection=conn)
        self.assertIsNone(cash.item)

    def test_missing_liability_mapping_fails_closed_before_cash_receipt(self):
        conn = Connection([("open", date(2026, 3, 21), date(2027, 3, 20)),
            ("open", "IRR", self.business), (self.business, True), None])
        cash = Cash()
        service = CustomerAdvanceService(
            lambda: self.fail("caller connection required"), cash,
            Mapping(error=AccountMappingError("missing")),
        )
        with self.assertRaises(AccountMappingError):
            service.receive(self.receipt, connection=conn)
        self.assertIsNone(cash.item)

    def test_idempotent_replay_does_not_create_second_cash_receipt(self):
        advance_id, cash_id = uuid4(), uuid4()
        prior = (advance_id, cash_id, uuid4(), self.party, 10000, "IRR", self.receipt.effective_date,
                 None, "1", "ROUND_HALF_UP")
        conn = Connection([("open", date(2026, 3, 21), date(2027, 3, 20)),
            ("open", "IRR", self.business), (self.business, True), prior])
        cash = Cash()
        service = CustomerAdvanceService(lambda: self.fail("caller connection required"), cash, Mapping())
        self.assertEqual(service.receive(self.receipt, connection=conn), (advance_id, cash_id))
        self.assertIsNone(cash.item)

    def test_base_currency_application_posts_liability_release_without_cash(self):
        advance_id, obligation_id, application_id = uuid4(), uuid4(), uuid4()
        conn = Connection([
            ("open", date(2026, 3, 21), date(2027, 3, 20)),
            ("open", "IRR"),
            (advance_id, self.party, "IRR", 10000, "IRR"),
            (self.party, "receivable", "IRR", 8000, 0, "open", "IRR", 8000),
            None, (0,), (1,), (application_id,),
        ])
        journals = Journals()
        cash = Cash()
        service = CustomerAdvanceService(lambda: self.fail("caller connection required"),
                                         cash, Mapping(), journals)
        result = service.apply_to_obligation(
            ledger_id=self.ledger, advance_id=advance_id, obligation_id=obligation_id,
            amount_minor=6000, fiscal_period_id=self.period,
            effective_date=self.receipt.effective_date, journal_no=1,
            idempotency_key="apply-6000", connection=conn,
        )
        self.assertEqual(result[0], application_id)
        self.assertEqual(journals.kwargs["source_type"], "customer_advance_application")
        self.assertEqual(journals.kwargs["lines"][0].debit_minor, 6000)
        self.assertEqual(journals.kwargs["lines"][1].credit_minor, 6000)
        self.assertIsNone(cash.item)
        self.assertFalse(conn.committed)

    def test_application_reversal_posts_compensating_journal_without_cash(self):
        application_id, reversal_id = uuid4(), uuid4()
        advance_id, obligation_id = uuid4(), uuid4()
        conn = Connection([
            ("open", date(2026, 3, 21), date(2027, 3, 20)),
            ("open", "IRR"),
            None,
            (advance_id, obligation_id, self.party, "IRR", 6000, 6000),
            (0,),
            (4,),
            (reversal_id,),
        ])
        journals, cash = Journals(), Cash()
        service = CustomerAdvanceService(lambda: self.fail("caller connection required"),
                                         cash, Mapping(), journals)
        result = service.reverse_application(
            ledger_id=self.ledger, application_id=application_id,
            amount_minor=2000, fiscal_period_id=self.period,
            effective_date=self.receipt.effective_date, journal_no=4,
            reason="Correct duplicate allocation", idempotency_key="reverse-2k",
            connection=conn,
        )
        self.assertEqual(result[0], reversal_id)
        self.assertEqual(journals.kwargs["source_type"], "customer_advance_application_reversal")
        self.assertEqual(journals.kwargs["lines"][0].debit_minor, 2000)
        self.assertEqual(journals.kwargs["lines"][1].credit_minor, 2000)
        self.assertIsNone(cash.item)
        self.assertFalse(conn.committed)

    def test_application_reversal_cannot_exceed_unreversed_original_amount(self):
        application_id, advance_id, obligation_id = uuid4(), uuid4(), uuid4()
        conn = Connection([
            ("open", date(2026, 3, 21), date(2027, 3, 20)),
            ("open", "IRR"),
            None,
            (advance_id, obligation_id, self.party, "IRR", 6000, 6000),
            (3000,),
        ])
        journals = Journals()
        service = CustomerAdvanceService(lambda: self.fail("caller connection required"),
                                         Cash(), Mapping(), journals)
        with self.assertRaises(CustomerAdvanceError):
            service.reverse_application(
                ledger_id=self.ledger, application_id=application_id,
                amount_minor=4000, fiscal_period_id=self.period,
                effective_date=self.receipt.effective_date, journal_no=4,
                reason="Over reversal", idempotency_key="reverse-too-much",
                connection=conn,
            )
        self.assertIsNone(journals.kwargs)

    def test_application_requires_journal_service(self):
        service = CustomerAdvanceService(lambda: self.fail("must fail before opening a connection"),
                                         Cash(), Mapping())
        with self.assertRaises(CustomerAdvanceError):
            service.apply_to_obligation(
                ledger_id=self.ledger, advance_id=uuid4(), obligation_id=uuid4(),
                amount_minor=1, fiscal_period_id=self.period,
                effective_date=self.receipt.effective_date, journal_no=1,
                idempotency_key="apply-one",
            )

    def test_idempotency_key_reserves_prefix_space_for_cash_record(self):
        long_item = CustomerAdvanceReceipt(
            ledger_id=self.ledger, party_id=self.party, financial_account_id=self.bank,
            fiscal_period_id=self.period, amount_minor=1, base_amount_minor=1,
            currency="IRR", effective_date=self.receipt.effective_date,
            idempotency_key="x" * 113, description="Advance",
        )
        service = CustomerAdvanceService(lambda: self.fail("validation before connection"), Cash(), Mapping())
        with self.assertRaises(CustomerAdvanceError):
            service.receive(long_item)


if __name__ == "__main__":
    unittest.main()
