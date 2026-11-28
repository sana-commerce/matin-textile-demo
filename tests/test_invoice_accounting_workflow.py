"""Tests for shared-transaction invoice accounting orchestration."""
import unittest
from datetime import date
from uuid import uuid4

from sana_accounting.invoice_adapter import InvoiceObligationSource
from sana_accounting.obligations import ObligationError
from sana_accounting.posting import JournalLine
from sana_accounting.workflows import InvoiceAccountingWorkflow


class FakeObligations:
    def __init__(self):
        self.connection = None
        self.created = None
    def create(self, item, *, connection=None):
        self.connection = connection
        self.created = item
        return item.document_id


class FakeJournals:
    def __init__(self):
        self.connection = None
        self.kwargs = None
    def post(self, **kwargs):
        self.connection = kwargs.pop("connection")
        self.kwargs = kwargs
        return uuid4()


class InvoiceAccountingWorkflowTests(unittest.TestCase):
    def source(self, **changes):
        values = dict(
            ledger_id=uuid4(), party_id=uuid4(), source_module="sales",
            source_id=uuid4(), invoice_number="S-500", status="posted",
            issue_date=date(2026, 11, 28), currency="IRR", total_minor=50000,
        )
        values.update(changes)
        return InvoiceObligationSource(**values)

    def test_obligation_and_journal_receive_exact_same_connection(self):
        obligations, journals, connection = FakeObligations(), FakeJournals(), object()
        workflow = InvoiceAccountingWorkflow(obligations, journals)
        lines = [JournalLine(uuid4(), "IRR", debit_minor=50000, base_debit_minor=50000),
                 JournalLine(uuid4(), "IRR", credit_minor=50000, base_credit_minor=50000)]
        obligation_id, journal_id = workflow.post_invoice(
            source=self.source(), fiscal_period_id=uuid4(), journal_no=12,
            journal_date=date(2026, 11, 28), description="Sales invoice S-500",
            lines=lines, idempotency_key="invoice:S-500", connection=connection,
        )
        self.assertEqual(obligation_id, self.source_id(obligations.created))
        self.assertEqual(obligations.connection, connection)
        self.assertEqual(journals.connection, connection)
        self.assertIsNotNone(journal_id)
        self.assertEqual(journals.kwargs["source_type"], "invoice")

    def source_id(self, item):
        return item.document_id

    def test_connection_is_mandatory(self):
        workflow = InvoiceAccountingWorkflow(FakeObligations(), FakeJournals())
        with self.assertRaises(ValueError):
            workflow.post_invoice(
                source=self.source(), fiscal_period_id=uuid4(), journal_no=1,
                journal_date=date(2026, 11, 28), description="Invoice",
                lines=[], idempotency_key="x", connection=None,
            )

    def test_unposted_invoice_is_rejected_before_writes(self):
        obligations, journals = FakeObligations(), FakeJournals()
        workflow = InvoiceAccountingWorkflow(obligations, journals)
        with self.assertRaises(ObligationError):
            workflow.post_invoice(
                source=self.source(status="draft"), fiscal_period_id=uuid4(),
                journal_no=1, journal_date=date(2026, 11, 28),
                description="Invoice", lines=[], idempotency_key="x",
                connection=object(),
            )
        self.assertIsNone(obligations.created)
        self.assertIsNone(journals.kwargs)


if __name__ == "__main__":
    unittest.main()
