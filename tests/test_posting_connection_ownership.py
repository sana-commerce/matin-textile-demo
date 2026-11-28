"""Shared-connection and idempotency replay tests for journal posting."""
import unittest
from datetime import date
from decimal import Decimal
from uuid import uuid4

from sana_accounting.posting import JournalLine, JournalPostingService, PostingError, validate_lines


class ReplayCursor:
    def __init__(self, journal_id, period_id, journal_date, source_id, line):
        self.journal_id = journal_id
        self.period_id = period_id
        self.journal_date = journal_date
        self.source_id = source_id
        self.line = line
        self.current = None
    def execute(self, sql, params=None):
        if "FROM sana_fiscal_period" in sql:
            self.current = ("open", date(2026, 1, 1), date(2026, 12, 29))
        elif "FROM sana_ledger" in sql:
            self.current = ("open",)
        elif "FROM sana_journal WHERE ledger_id" in sql:
            self.current = (self.journal_id, self.period_id, 9, self.journal_date,
                            "sales", "invoice", self.source_id, "Invoice A", "posted")
        elif "FROM sana_journal_line" in sql:
            self.current = self.line
        else:
            raise AssertionError("Unexpected SQL in replay test: " + sql)
    def fetchone(self):
        return self.current
    def fetchall(self):
        return self.current


class ReplayConnection:
    def __init__(self, cursor):
        self.c = cursor
        self.commits = self.rollbacks = self.closes = 0
    def cursor(self):
        return self.c
    def commit(self):
        self.commits += 1
    def rollback(self):
        self.rollbacks += 1
    def close(self):
        self.closes += 1


class JournalExchangeRateValidationTests(unittest.TestCase):
    def test_exchange_rates_must_be_positive_and_finite(self):
        valid = [
            JournalLine(uuid4(), "USD", debit_minor=100, base_debit_minor=4200,
                        exchange_rate="42"),
            JournalLine(uuid4(), "USD", credit_minor=100, base_credit_minor=4200,
                        exchange_rate="42"),
        ]
        validate_lines(valid)
        for invalid_rate in ("0", "-1", "NaN", "Infinity", "not-a-rate"):
            lines = [
                JournalLine(uuid4(), "USD", debit_minor=100, base_debit_minor=4200,
                            exchange_rate=invalid_rate),
                JournalLine(uuid4(), "USD", credit_minor=100, base_credit_minor=4200,
                            exchange_rate="42"),
            ]
            with self.subTest(rate=invalid_rate), self.assertRaises(PostingError):
                validate_lines(lines)


class JournalConnectionOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.ledger_id, self.period_id = uuid4(), uuid4()
        self.journal_id, self.source_id = uuid4(), uuid4()
        self.account_a, self.account_b = uuid4(), uuid4()
        self.party_id = uuid4()
        self.day = date(2026, 11, 28)
        self.lines = [
            JournalLine(self.account_a, "IRR", debit_minor=100,
                        base_debit_minor=100, party_id=self.party_id),
            JournalLine(self.account_b, "IRR", credit_minor=100,
                        base_credit_minor=100),
        ]
        self.rows = [
            (self.account_a, self.party_id, None, "IRR", 100, 0, 100, 0, Decimal("1"), None),
            (self.account_b, None, None, "IRR", 0, 100, 0, 100, Decimal("1"), None),
        ]

    def call(self, connection, lines=None):
        return JournalPostingService(lambda: self.fail("factory must not be used")).post(
            ledger_id=self.ledger_id, fiscal_period_id=self.period_id,
            journal_no=9, journal_date=self.day, source_module="sales",
            source_type="invoice", source_id=self.source_id, description="Invoice A",
            lines=lines or self.lines, idempotency_key="invoice:A:v1",
            connection=connection,
        )

    def test_matching_replay_does_not_commit_or_close_external_connection(self):
        conn = ReplayConnection(ReplayCursor(
            self.journal_id, self.period_id, self.day, self.source_id, self.rows[0:1] + self.rows[1:]))
        result = self.call(conn)
        self.assertEqual(result, self.journal_id)
        self.assertEqual((conn.commits, conn.rollbacks, conn.closes), (0, 0, 0))

    def test_same_key_with_different_lines_is_rejected_without_owning_transaction(self):
        conn = ReplayConnection(ReplayCursor(
            self.journal_id, self.period_id, self.day, self.source_id, self.rows))
        changed = [self.lines[0], JournalLine(self.account_b, "IRR",
                   credit_minor=99, base_credit_minor=99)]
        with self.assertRaises(PostingError):
            self.call(conn, changed)
        self.assertEqual((conn.commits, conn.rollbacks, conn.closes), (0, 0, 0))


if __name__ == "__main__":
    unittest.main()
