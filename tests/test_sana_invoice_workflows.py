import unittest
from decimal import Decimal
from uuid import uuid4

from sana_accounting.posting import JournalLine
from sana_core.invoice_workflows import (
    InvoiceLineInput, InvoicePostingService, InvoiceWorkflowError,
    _normalize_lines, _validate_counterparty_journal,
)


class InvoiceArithmeticTests(unittest.TestCase):
    def test_sales_and_purchase_line_arithmetic(self):
        lines = [
            InvoiceLineInput(uuid4(), "Fabric A", "10.250", "m", 12000, 5000),
            InvoiceLineInput(uuid4(), "Fabric B", "2", "m", 8000, 0),
        ]
        normalized, gross, discounts = _normalize_lines(lines)
        self.assertEqual(gross, 139000)
        self.assertEqual(discounts, 5000)
        self.assertEqual(sum(row[4] for row in normalized), 134000)

    def test_fractional_meter_rounds_half_up_to_minor_unit(self):
        normalized, gross, discounts = _normalize_lines([
            InvoiceLineInput(uuid4(), "Fabric", Decimal("0.125"), "m", 1001, 0)
        ])
        self.assertEqual(gross, 125)
        self.assertEqual(discounts, 0)

    def test_rejects_float_quantity_precision_and_invalid_discount(self):
        with self.assertRaises(InvoiceWorkflowError):
            _normalize_lines([InvoiceLineInput(uuid4(), "Fabric", 1.2345, "m", 100, 0)])
        with self.assertRaises(InvoiceWorkflowError):
            _normalize_lines([InvoiceLineInput(uuid4(), "Fabric", 1, "m", 100, 101)])

    def test_rejects_non_integer_money(self):
        with self.assertRaises(InvoiceWorkflowError):
            _normalize_lines([InvoiceLineInput(uuid4(), "Fabric", 1, "m", 100.5, 0)])


    def test_sales_journal_must_debit_customer_receivable_exactly(self):
        party = uuid4()
        valid = [
            JournalLine(uuid4(), "IRR", debit_minor=1000, base_debit_minor=1000,
                        party_id=party),
            JournalLine(uuid4(), "IRR", credit_minor=1000, base_credit_minor=1000),
        ]
        _validate_counterparty_journal("sales", party, "IRR", 1000, 1000, "1", valid)
        with self.assertRaises(InvoiceWorkflowError):
            _validate_counterparty_journal("sales", party, "IRR", 999, 1000, "1", valid)

    def test_purchase_journal_must_credit_supplier_payable_exactly(self):
        party = uuid4()
        valid = [
            JournalLine(uuid4(), "IRR", credit_minor=2000, base_credit_minor=2000,
                        party_id=party),
            JournalLine(uuid4(), "IRR", debit_minor=2000, base_debit_minor=2000),
        ]
        _validate_counterparty_journal("purchases", party, "IRR", 2000, 2000, "1", valid)
        with self.assertRaises(InvoiceWorkflowError):
            _validate_counterparty_journal("purchases", party, "IRR", 1999, 2000, "1", valid)

    def test_foreign_invoice_counterparty_must_match_transaction_and_base_totals(self):
        party = uuid4()
        lines = [
            JournalLine(uuid4(), "USD", debit_minor=100, base_debit_minor=4200,
                        exchange_rate="42", party_id=party),
            JournalLine(uuid4(), "USD", credit_minor=100, base_credit_minor=4200,
                        exchange_rate="42"),
        ]
        _validate_counterparty_journal("sales", party, "USD", 100, 4200, "42", lines)
        with self.assertRaises(InvoiceWorkflowError):
            _validate_counterparty_journal("sales", party, "USD", 100, 4199, "42", lines)
        wrong_rate = [
            JournalLine(uuid4(), "USD", debit_minor=100, base_debit_minor=4200,
                        exchange_rate="41", party_id=party),
            JournalLine(uuid4(), "USD", credit_minor=100, base_credit_minor=4200,
                        exchange_rate="41"),
        ]
        with self.assertRaises(InvoiceWorkflowError):
            _validate_counterparty_journal("sales", party, "USD", 100, 4200, "42", wrong_rate)

    def test_invoice_service_requires_valid_source_module(self):
        service = InvoicePostingService(None, None)
        with self.assertRaises(InvoiceWorkflowError):
            service.create_and_post(None, None, source_module="inventory",
                ledger_id=uuid4(), counterparty_party_id=uuid4(), invoice_number="X",
                issue_date=None, currency="IRR", subtotal_minor=1, discount_minor=0,
                tax_minor=0, total_minor=1, lines=[], fiscal_period_id=uuid4(),
                journal_no=1, journal_lines=[], idempotency_key="x")


if __name__ == "__main__":
    unittest.main()
