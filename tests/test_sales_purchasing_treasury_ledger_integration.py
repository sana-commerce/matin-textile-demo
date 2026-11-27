import unittest
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import sana_core.db as db_module
from sana_core.models import (
    Base, Organization, Person, SupplierAccount, CustomerAccount,
    StockItem, StockLocation, PurchaseOrderLine, PurchaseReceiptLine,
    InventoryLot, LedgerAccount, SupplierAccountingRule, SupplierBill,
    JournalEntry, JournalLine, CustomerReceiptAllocation, TreasuryCheck,
    TreasuryCheckTransfer,
)
from sana_core.purchasing import (
    create_purchase_order, receive_purchase_order, inspect_purchase_receipt,
)
from sana_core.payables import create_supplier_bill, post_supplier_bill
from sana_core.sales import (
    create_sales_order, add_sales_order_line, confirm_sales_order,
    configure_sales_invoice_accounting, issue_sales_invoice,
    post_sales_invoice_journal, record_customer_receipt, allocate_customer_receipt,
)
from sana_core.finance import allocate_received_check
from sana_core.treasury import (
    receive_check, create_supplier_check_transfer,
    acknowledge_supplier_check_transfer, record_supplier_check_transfer_clear,
)


class SalesPurchasingTreasuryLedgerIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.previous_engine, self.previous_factory = db_module._engine, db_module._factory
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        db_module._engine = self.engine
        db_module._factory = sessionmaker(
            bind=self.engine, autoflush=False, expire_on_commit=False,
        )
        Base.metadata.create_all(self.engine)
        now = datetime.now(timezone.utc)
        with db_module.session_scope() as db:
            org = Organization(
                code="CROSS-ENGINE", legal_name="Cross Engine Test",
                display_name="Cross Engine Test",
            )
            supplier_person = Person(person_type="company", display_name="Textile mill")
            customer_person = Person(person_type="company", display_name="Garment maker")
            db.add_all([org, supplier_person, customer_person])
            db.flush()
            supplier = SupplierAccount(
                organization_id=org.id, person_id=supplier_person.id,
                account_code="SUP-CROSS", currency="IRR", is_active=True,
                payment_terms_days=30,
            )
            customer = CustomerAccount(
                organization_id=org.id, person_id=customer_person.id,
                account_code="CUS-CROSS", credit_limit_minor=0,
                credit_currency="IRR", credit_control_enabled=False,
                is_active=True,
            )
            item = StockItem(
                organization_id=org.id, sku="FAB-CROSS-01",
                title="Grey suiting fabric", base_unit="meter", is_active=True,
            )
            location = StockLocation(
                organization_id=org.id, code="WH-CROSS",
                name="Main warehouse", is_active=True,
            )
            db.add_all([supplier, customer, item, location])
            db.flush()
            specs = [
                ("AP", "Supplier payable", "liability"),
                ("PUR", "Purchase expense", "expense"),
                ("RC", "Received checks", "asset"),
                ("AR", "Customer receivable", "asset"),
                ("REV", "Sales revenue", "revenue"),
                ("CASH", "Cash", "asset"),
            ]
            accounts = {}
            for code, title, account_type in specs:
                account = LedgerAccount(
                    organization_id=org.id, code=code, title=title,
                    account_type=account_type, currency="IRR", is_active=True,
                )
                db.add(account)
                db.flush()
                accounts[code] = account.id
            db.add(SupplierAccountingRule(
                organization_id=org.id,
                accounts_payable_account_id=accounts["AP"],
                purchase_expense_account_id=accounts["PUR"],
                received_check_account_id=accounts["RC"],
                is_active=True,
            ))
            self.org_id = org.id
            self.supplier_id, self.customer_id = supplier.id, customer.id
            self.supplier_person_id, self.customer_person_id = supplier_person.id, customer_person.id
            self.item_id, self.location_id = item.id, location.id
            self.account_ids = accounts

    def tearDown(self):
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()
        db_module._engine, db_module._factory = self.previous_engine, self.previous_factory

    def test_purchase_sale_receipt_and_supplier_check_settlement_share_one_ledger(self):
        now = datetime.now(timezone.utc)
        # Purchasing: order -> physical receipt -> quality acceptance -> supplier bill.
        purchase_order_id = create_purchase_order(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            order_no="PO-CROSS-001",
            lines=[{"stock_item_id": self.item_id, "quantity": "10", "unit_price_minor": 1000}],
        )
        with db_module.session_scope() as db:
            po_line_id = db.scalar(select(PurchaseOrderLine.id).where(
                PurchaseOrderLine.purchase_order_id == purchase_order_id
            ))
        receipt_id = receive_purchase_order(
            purchase_order_id=purchase_order_id, location_id=self.location_id,
            receipt_no="GRN-CROSS-001",
            lines=[{"purchase_order_line_id": po_line_id, "quantity": "10", "lot_code": "CROSS-ROLL-001"}],
        )
        with db_module.session_scope() as db:
            receipt_line_id = db.scalar(select(PurchaseReceiptLine.id).where(
                PurchaseReceiptLine.receipt_id == receipt_id
            ))
        inspect_purchase_receipt(
            receipt_id=receipt_id,
            decisions=[{"receipt_line_id": receipt_line_id, "outcome": "accepted"}],
            memo="Cross-engine test: accepted roll",
        )
        supplier_bill_id = create_supplier_bill(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            supplier_invoice_no="SUP-CROSS-INV-001", invoice_date=now,
            purchase_order_id=purchase_order_id,
            lines=[{
                "description": "10 meters grey suiting fabric",
                "quantity": "10", "unit_price_minor": 1000,
                "purchase_order_line_id": po_line_id,
            }],
        )
        purchase_journal_id = post_supplier_bill(supplier_bill_id)

        # Sales: reserve received inventory -> invoice -> customer cash receipt.
        configure_sales_invoice_accounting(
            organization_id=self.org_id,
            receivable_account_id=self.account_ids["AR"],
            sales_revenue_account_id=self.account_ids["REV"],
            cash_account_id=self.account_ids["CASH"],
        )
        order_id = create_sales_order(
            organization_id=self.org_id, customer_account_id=self.customer_id,
            order_no="SO-CROSS-001", currency="IRR",
        )
        add_sales_order_line(
            order_id=order_id, stock_item_id=self.item_id,
            quantity="2", unit_price_minor=3000,
        )
        confirm_sales_order(order_id=order_id)
        invoice_id = issue_sales_invoice(order_id=order_id)
        sales_journal_id = post_sales_invoice_journal(invoice_id=invoice_id)
        receipt_payment_id = record_customer_receipt(
            organization_id=self.org_id, customer_account_id=self.customer_id,
            amount_minor=6000, currency="IRR", method="cash",
            reference="CASH-CROSS-001",
        )
        allocate_customer_receipt(
            receipt_id=receipt_payment_id, invoice_id=invoice_id, amount_minor=6000,
        )

        # Treasury: customer-originated check remains separately in custody,
        # then is allocated and endorsed to settle the supplier payable.
        check_id = receive_check(
            organization_id=self.org_id, check_number="CHECK-CROSS-001",
            amount_minor=10000, due_date=now + timedelta(days=10),
            received_from_person_id=self.customer_person_id,
        )
        allocate_received_check(check_id, "supplier_bill", supplier_bill_id, 10000)
        transfer_id = create_supplier_check_transfer(
            check_id=check_id, supplier_account_id=self.supplier_id,
            evidence_reference="DELIVERY-CROSS-001",
        )
        acknowledge_supplier_check_transfer(
            transfer_id=transfer_id, evidence_reference="ACK-CROSS-001",
        )
        record_supplier_check_transfer_clear(
            transfer_id=transfer_id, evidence_reference="BANK-CROSS-001",
        )

        with db_module.session_scope() as db:
            bill = db.get(SupplierBill, supplier_bill_id)
            invoice = db.scalar(select(__import__("sana_core.models", fromlist=["SalesInvoice"]).SalesInvoice).where(
                __import__("sana_core.models", fromlist=["SalesInvoice"]).SalesInvoice.id == invoice_id
            ))
            check = db.get(TreasuryCheck, check_id)
            transfer = db.get(TreasuryCheckTransfer, transfer_id)
            purchase_entry = db.get(JournalEntry, purchase_journal_id)
            sales_entry = db.get(JournalEntry, sales_journal_id)
            transfer_entry = db.get(JournalEntry, transfer.settlement_journal_entry_id)
            allocation = db.scalar(select(CustomerReceiptAllocation).where(
                CustomerReceiptAllocation.receipt_id == receipt_payment_id
            ))
            receipt_entry = db.get(JournalEntry, allocation.journal_entry_id)
            self.assertEqual(bill.status, "posted")
            self.assertEqual(bill.accounting_journal_entry_id, purchase_journal_id)
            self.assertEqual(invoice.status, "paid")
            self.assertEqual(check.status, "cleared")
            self.assertEqual(transfer.status, "cleared")
            for entry in (purchase_entry, sales_entry, transfer_entry, receipt_entry):
                self.assertEqual(entry.status, "posted")
                lines = list(db.scalars(select(JournalLine).where(
                    JournalLine.journal_entry_id == entry.id
                )))
                self.assertEqual(
                    sum(line.debit_minor for line in lines),
                    sum(line.credit_minor for line in lines),
                )
            self.assertEqual(
                db.query(JournalEntry).filter(JournalEntry.organization_id == self.org_id).count(),
                4,
            )


if __name__ == "__main__":
    unittest.main()
