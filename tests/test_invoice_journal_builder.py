import unittest
from uuid import uuid4

from sana_accounting.invoice_journal_builder import (
    InvoiceAmounts, InvoiceJournalBuilder, InvoiceJournalBuildError,
)


class FakeMappings:
    def __init__(self):
        self.accounts = {}

    def get_required_mappings(self, *, ledger_id, mapping_codes, connection):
        return {code: self.accounts.setdefault(code, uuid4()) for code in mapping_codes}


class InvoiceJournalBuilderTests(unittest.TestCase):
    def setUp(self):
        self.builder = InvoiceJournalBuilder(FakeMappings())
        self.ledger = uuid4()
        self.party = uuid4()

    def build(self, source, amounts, **kwargs):
        return self.builder.build(
            connection=object(), ledger_id=self.ledger,
            counterparty_party_id=self.party, currency="IRR",
            base_currency="IRR", source_module=source,
            amounts=amounts, **kwargs
        )

    def test_sales_gross_revenue_discount_and_tax_balance(self):
        lines = self.build("sales", InvoiceAmounts(10000, 500, 500, 1800, 10800))
        self.assertEqual(sum(x.base_debit_minor for x in lines), 11800)
        self.assertEqual(sum(x.base_credit_minor for x in lines), 11800)
        self.assertEqual(sum(x.debit_minor for x in lines if x.party_id == self.party), 10800)

    def test_purchase_requires_explicit_cost_treatment(self):
        amounts = InvoiceAmounts(10000, 500, 500, 1800, 10800)
        with self.assertRaises(InvoiceJournalBuildError):
            self.build("purchases", amounts)
        lines = self.build("purchases", amounts, purchase_cost_mapping="inventory_asset")
        self.assertEqual(sum(x.base_debit_minor for x in lines), 11800)
        self.assertEqual(sum(x.base_credit_minor for x in lines), 11800)
        self.assertEqual(sum(x.credit_minor for x in lines if x.party_id == self.party), 10800)

    def test_tax_mapping_not_required_when_tax_is_zero(self):
        lines = self.build("sales", InvoiceAmounts(10000, 0, 0, 0, 10000))
        self.assertEqual(len(lines), 2)

    def test_rejects_unreconciled_amounts_and_foreign_currency(self):
        with self.assertRaises(InvoiceJournalBuildError):
            self.build("sales", InvoiceAmounts(10000, 0, 0, 100, 10000))
        with self.assertRaises(InvoiceJournalBuildError):
            self.builder.build(
                connection=object(), ledger_id=self.ledger,
                counterparty_party_id=self.party, currency="USD",
                base_currency="IRR", source_module="sales",
                amounts=InvoiceAmounts(10000, 0, 0, 0, 10000),
            )

    def test_foreign_currency_requires_and_uses_base_amount_snapshots(self):
        tx = InvoiceAmounts(10000, 500, 500, 1800, 10800)
        base = InvoiceAmounts(420000, 21000, 21000, 75600, 453600)
        with self.assertRaises(InvoiceJournalBuildError):
            self.builder.build(
                connection=object(), ledger_id=self.ledger,
                counterparty_party_id=self.party, currency="USD",
                base_currency="IRR", source_module="sales", amounts=tx,
            )
        lines = self.builder.build(
            connection=object(), ledger_id=self.ledger,
            counterparty_party_id=self.party, currency="USD",
            base_currency="IRR", source_module="sales", amounts=tx,
            base_amounts=base, exchange_rate="42",
        )
        receivable = next(x for x in lines if x.party_id == self.party)
        self.assertEqual(receivable.debit_minor, 10800)
        self.assertEqual(receivable.base_debit_minor, 453600)
        self.assertTrue(all(x.exchange_rate == "42" for x in lines))


if __name__ == "__main__":
    unittest.main()
