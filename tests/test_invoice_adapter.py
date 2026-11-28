"""Validation tests for invoice-to-obligation integration."""
import unittest
from datetime import date
from uuid import uuid4

from sana_accounting.invoice_adapter import InvoiceObligationAdapter, InvoiceObligationSource
from sana_accounting.obligations import ObligationError


class InvoiceObligationAdapterTests(unittest.TestCase):
    def source(self, **changes):
        values = dict(
            ledger_id=uuid4(), party_id=uuid4(),
            source_module="sales", source_id=uuid4(), invoice_number="S-1001",
            status="posted", issue_date=date(2026, 11, 28), currency="irr",
            total_minor=125000, due_date=date(2026, 12, 28),
        )
        values.update(changes)
        return InvoiceObligationSource(**values)

    def test_sales_invoice_maps_to_receivable(self):
        class FakeObligations:
            def create(self, item, *, connection=None):
                self.item = item
                return item.document_id
        fake = FakeObligations()
        result = InvoiceObligationAdapter(fake).create_from_invoice(self.source())
        self.assertEqual(result, fake.item.document_id)
        self.assertEqual(fake.item.direction, "receivable")
        self.assertEqual(fake.item.source_module, "sales")
        self.assertEqual(fake.item.currency, "IRR")

    def test_purchase_invoice_maps_to_payable(self):
        class FakeObligations:
            def create(self, item, *, connection=None):
                self.item = item
                return item.document_id
        fake = FakeObligations()
        InvoiceObligationAdapter(fake).create_from_invoice(
            self.source(source_module="purchases"))
        self.assertEqual(fake.item.direction, "payable")

    def test_draft_invoice_rejected_before_database(self):
        adapter = InvoiceObligationAdapter(None)
        with self.assertRaises(ObligationError):
            adapter.create_from_invoice(self.source(status="draft"))

    def test_unknown_module_rejected(self):
        with self.assertRaises(ObligationError):
            InvoiceObligationAdapter.validate(self.source(source_module="inventory"))

    def test_non_integer_total_rejected(self):
        with self.assertRaises(ObligationError):
            InvoiceObligationAdapter.validate(self.source(total_minor=100.25))

    def test_due_date_before_issue_date_rejected(self):
        with self.assertRaises(ObligationError):
            InvoiceObligationAdapter.validate(
                self.source(due_date=date(2026, 11, 1)))


if __name__ == "__main__":
    unittest.main()
