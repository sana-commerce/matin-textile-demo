import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import sana_core.db as db_module
from sana_core.models import (
    Base, CustomerAccount, CustomerReceipt, InventoryLot, InventoryReservation,
    JournalEntry, JournalLine, LedgerAccount, Organization, Person, SalesInvoice,
    SalesInvoiceLine, SalesOrder, SalesReturn, SalesReturnLine,
    StockItem, StockLocation,
)
from sana_core.sales import (
    SalesRuleError, add_sales_order_line, approve_sales_order_credit,
    configure_customer_credit_terms, confirm_sales_order, create_sales_order,
    allocate_customer_receipt, configure_sales_invoice_accounting,
    evaluate_sales_order_credit, get_customer_credit_summary, get_customer_receipt_summary,
    get_customer_receivables_report,
    get_sales_invoice, issue_sales_invoice, post_sales_invoice_journal,
    record_customer_receipt, reject_sales_order_credit,
    complete_sales_return_inspection, receive_sales_return,
)


class SalesCreditControlIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.previous_engine = db_module._engine
        self.previous_factory = db_module._factory
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        db_module._engine = self.engine
        db_module._factory = sessionmaker(
            bind=self.engine, autoflush=False, expire_on_commit=False,
        )
        Base.metadata.create_all(self.engine)
        with db_module.session_scope() as db:
            org = Organization(code="CREDIT-TEST", legal_name="Credit Test", display_name="Credit Test")
            person = Person(person_type="individual", display_name="Test Customer")
            db.add_all([org, person])
            db.flush()
            self.organization_id, self.person_id = org.id, person.id
            customer = CustomerAccount(
                organization_id=org.id,
                person_id=person.id,
                account_code="CUST-001",
                relationship_type="customer",
                relationship_status="active",
                credit_limit_minor=10000,
                credit_currency="IRR",
                credit_control_enabled=True,
                payment_terms_days=30,
            )
            item = StockItem(
                organization_id=org.id,
                sku="FAB-001",
                title="Test fabric",
                base_unit="meter",
            )
            location = StockLocation(
                organization_id=org.id,
                code="WH-1",
                name="Main warehouse",
            )
            db.add_all([customer, item, location])
            db.flush()
            self.customer_id, self.item_id, self.location_id = customer.id, item.id, location.id
            db.add(InventoryLot(
                organization_id=org.id,
                stock_item_id=item.id,
                location_id=location.id,
                lot_code="LOT-001",
                quantity_received=Decimal("20.000"),
                quantity_on_hand=Decimal("20.000"),
                quantity_reserved=Decimal("0.000"),
                quality_status="available",
                received_at=datetime.now(timezone.utc),
            ))

    def tearDown(self):
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()
        db_module._engine = self.previous_engine
        db_module._factory = self.previous_factory

    def _new_order(self, order_no="ORD-001", currency="IRR", qty="2", price=7500):
        order_id = create_sales_order(
            organization_id=self.organization_id,
            customer_account_id=self.customer_id,
            order_no=order_no,
            currency=currency,
        )
        add_sales_order_line(
            order_id=order_id,
            stock_item_id=self.item_id,
            quantity=qty,
            unit_price_minor=price,
        )
        return order_id

    def test_credit_terms_configuration_and_summary(self):
        summary = get_customer_credit_summary(self.customer_id)
        self.assertEqual(summary["remaining_credit_minor"], 10000)
        configure_customer_credit_terms(
            customer_account_id=self.customer_id,
            credit_limit_minor=25000,
            credit_currency="irr",
            enabled=True,
            payment_terms_days=45,
        )
        updated = get_customer_credit_summary(self.customer_id)
        self.assertEqual(updated["credit_limit_minor"], 25000)
        self.assertEqual(updated["credit_currency"], "IRR")
        self.assertEqual(updated["payment_terms_days"], 45)
        with self.assertRaises(SalesRuleError):
            configure_customer_credit_terms(
                customer_account_id=self.customer_id,
                credit_limit_minor=-1,
                credit_currency="IRR",
                enabled=True,
            )

    def test_invoice_numbering_and_tax_discount_freight_commission(self):
        configure_customer_credit_terms(
            customer_account_id=self.customer_id,
            credit_limit_minor=0,
            credit_currency="IRR",
            enabled=False,
        )
        order_id = self._new_order(order_no="ORD-INVOICE", qty="2", price=7500)
        confirm_sales_order(order_id=order_id)
        invoice_id = issue_sales_invoice(
            order_id=order_id,
            discount_minor=1000,
            tax_rate_bps=900,
            freight_minor=500,
            salesperson_person_id=self.person_id,
            commission_rate_bps=500,
            created_by=None,
        )
        invoice = get_sales_invoice(invoice_id)
        self.assertTrue(invoice["invoice_no"].startswith("CREDIT-TEST-INV-"))
        self.assertEqual(invoice["subtotal_minor"], 15000)
        self.assertEqual(invoice["discount_minor"], 1000)
        self.assertEqual(invoice["taxable_minor"], 14000)
        self.assertEqual(invoice["tax_minor"], 1260)
        self.assertEqual(invoice["freight_minor"], 500)
        self.assertEqual(invoice["total_minor"], 15760)
        self.assertEqual(invoice["commission_minor"], 700)
        self.assertEqual(len(invoice["lines"]), 1)
        with self.assertRaises(SalesRuleError):
            issue_sales_invoice(order_id=order_id)

        second_order = self._new_order(order_no="ORD-INVOICE-2", qty="1", price=3000)
        confirm_sales_order(order_id=second_order)
        second_invoice_id = issue_sales_invoice(order_id=second_order)
        second_invoice = get_sales_invoice(second_invoice_id)
        self.assertTrue(second_invoice["invoice_no"].endswith("000002"))

    def test_invoice_journal_is_balanced_and_idempotent(self):
        configure_customer_credit_terms(
            customer_account_id=self.customer_id,
            credit_limit_minor=0,
            credit_currency="IRR",
            enabled=False,
        )
        account_ids = {}
        account_specs = [
            ("AR", "Receivable", "asset"),
            ("REV", "Sales revenue", "revenue"),
            ("TAX", "Tax payable", "liability"),
            ("FRT", "Freight revenue", "revenue"),
            ("COMPEXP", "Commission expense", "expense"),
            ("COMPPAY", "Commission payable", "liability"),
        ]
        with db_module.session_scope() as db:
            organization_id = db.scalar(select(Organization.id).where(
                Organization.code == "CREDIT-TEST"
            ))
            for code, title, account_type in account_specs:
                account = LedgerAccount(
                    organization_id=organization_id,
                    code=code,
                    title=title,
                    account_type=account_type,
                    currency="IRR",
                )
                db.add(account)
                db.flush()
                account_ids[code] = account.id
        configure_sales_invoice_accounting(
            organization_id=organization_id,
            receivable_account_id=account_ids["AR"],
            sales_revenue_account_id=account_ids["REV"],
            tax_payable_account_id=account_ids["TAX"],
            freight_revenue_account_id=account_ids["FRT"],
            commission_expense_account_id=account_ids["COMPEXP"],
            commission_payable_account_id=account_ids["COMPPAY"],
        )
        order_id = self._new_order(order_no="ORD-POST-INVOICE", qty="2", price=7500)
        confirm_sales_order(order_id=order_id)
        invoice_id = issue_sales_invoice(
            order_id=order_id,
            discount_minor=1000,
            tax_rate_bps=900,
            freight_minor=500,
            salesperson_person_id=self.person_id,
            commission_rate_bps=500,
        )
        entry_id = post_sales_invoice_journal(invoice_id=invoice_id)
        self.assertEqual(post_sales_invoice_journal(invoice_id=invoice_id), entry_id)
        with db_module.session_scope() as db:
            entry = db.get(JournalEntry, entry_id)
            lines = list(db.scalars(select(JournalLine).where(
                JournalLine.journal_entry_id == entry_id
            )))
            invoice = db.get(SalesInvoice, invoice_id)
            self.assertEqual(entry.status, "posted")
            self.assertEqual(entry.source_type, "sales_invoice")
            self.assertEqual(invoice.accounting_journal_entry_id, entry_id)
            self.assertEqual(sum(line.debit_minor for line in lines), 16460)
            self.assertEqual(sum(line.credit_minor for line in lines), 16460)
            self.assertEqual(len(lines), 6)

    def test_customer_receipt_partially_and_fully_settles_invoice(self):
        account_ids = {}
        with db_module.session_scope() as db:
            organization_id = db.scalar(select(Organization.id).where(
                Organization.code == "CREDIT-TEST"
            ))
            for code, title, account_type in [
                ("AR-R", "Receivable", "asset"),
                ("REV-R", "Sales revenue", "revenue"),
                ("CASH-R", "Cash", "asset"),
                ("BANK-R", "Bank", "asset"),
            ]:
                account = LedgerAccount(
                    organization_id=organization_id,
                    code=code,
                    title=title,
                    account_type=account_type,
                    currency="IRR",
                )
                db.add(account)
                db.flush()
                account_ids[code] = account.id
        configure_sales_invoice_accounting(
            organization_id=organization_id,
            receivable_account_id=account_ids["AR-R"],
            sales_revenue_account_id=account_ids["REV-R"],
            cash_account_id=account_ids["CASH-R"],
            bank_account_id=account_ids["BANK-R"],
        )
        configure_customer_credit_terms(
            customer_account_id=self.customer_id,
            credit_limit_minor=10000,
            credit_currency="IRR",
            enabled=False,
            payment_terms_days=30,
        )
        order_id = self._new_order(order_no="ORD-RECEIPT", qty="2", price=7500)
        confirm_sales_order(order_id=order_id)
        invoice_id = issue_sales_invoice(order_id=order_id)
        post_sales_invoice_journal(invoice_id=invoice_id)
        existing_order_credit = evaluate_sales_order_credit(order_id)
        self.assertTrue(existing_order_credit["order_already_invoiced"])
        self.assertEqual(existing_order_credit["order_total_minor"], 0)
        self.assertEqual(existing_order_credit["projected_exposure_minor"], 15000)
        receipt_one = record_customer_receipt(
            organization_id=organization_id,
            customer_account_id=self.customer_id,
            amount_minor=7000,
            currency="IRR",
            method="cash",
            reference="CASH-REC-1",
        )
        allocate_customer_receipt(
            receipt_id=receipt_one,
            invoice_id=invoice_id,
            amount_minor=7000,
        )
        self.assertEqual(get_customer_receipt_summary(receipt_one)["unallocated_minor"], 0)
        self.assertEqual(get_customer_credit_summary(self.customer_id)["open_order_exposure_minor"], 8000)
        invoice_details = get_sales_invoice(invoice_id)
        aging = get_customer_receivables_report(
            organization_id=organization_id,
            customer_account_id=self.customer_id,
            as_of=invoice_details["invoice_date"] + timedelta(days=45),
        )
        self.assertEqual(aging["rows"][0]["outstanding_minor"], 8000)
        self.assertEqual(aging["rows"][0]["aging_bucket"], "days_1_30")
        self.assertEqual(aging["totals_by_currency"]["IRR"]["outstanding_minor"], 8000)
        with db_module.session_scope() as db:
            invoice = db.get(SalesInvoice, invoice_id)
            self.assertEqual(invoice.status, "partially_paid")
        receipt_two = record_customer_receipt(
            organization_id=organization_id,
            customer_account_id=self.customer_id,
            amount_minor=8000,
            currency="IRR",
            method="bank",
            reference="BANK-REC-2",
        )
        allocate_customer_receipt(
            receipt_id=receipt_two,
            invoice_id=invoice_id,
            amount_minor=8000,
        )
        self.assertEqual(get_customer_credit_summary(self.customer_id)["open_order_exposure_minor"], 0)
        with db_module.session_scope() as db:
            invoice = db.get(SalesInvoice, invoice_id)
            self.assertEqual(invoice.status, "paid")

    def test_return_enters_inspection_hold_then_posts_credit_note(self):
        configure_customer_credit_terms(
            customer_account_id=self.customer_id,
            credit_limit_minor=10000,
            credit_currency="IRR",
            enabled=False,
            payment_terms_days=30,
        )
        account_ids = {}
        with db_module.session_scope() as db:
            organization_id = db.scalar(select(Organization.id).where(
                Organization.code == "CREDIT-TEST"
            ))
            for code, title, account_type in [
                ("AR-RET", "Receivable", "asset"),
                ("REV-RET", "Sales revenue", "revenue"),
            ]:
                account = LedgerAccount(
                    organization_id=organization_id,
                    code=code,
                    title=title,
                    account_type=account_type,
                    currency="IRR",
                )
                db.add(account)
                db.flush()
                account_ids[code] = account.id
            location_id = db.scalar(select(StockLocation.id).where(
                StockLocation.organization_id == organization_id
            ))
        configure_sales_invoice_accounting(
            organization_id=organization_id,
            receivable_account_id=account_ids["AR-RET"],
            sales_revenue_account_id=account_ids["REV-RET"],
        )
        order_id = self._new_order(order_no="ORD-RETURN", qty="2", price=7500)
        confirm_sales_order(order_id=order_id)
        invoice_id = issue_sales_invoice(order_id=order_id)
        post_sales_invoice_journal(invoice_id=invoice_id)
        with db_module.session_scope() as db:
            invoice_line_id = db.scalar(
                select(SalesInvoiceLine.id).where(SalesInvoiceLine.invoice_id == invoice_id)
            )
        return_id = receive_sales_return(
            invoice_id=invoice_id,
            location_id=location_id,
            reason="Uncut roll returned for quality inspection",
            lines=[{"invoice_line_id": invoice_line_id, "quantity": "1.000"}],
        )
        with db_module.session_scope() as db:
            returned = db.get(SalesReturn, return_id)
            return_line = db.scalar(select(SalesReturnLine).where(
                SalesReturnLine.sales_return_id == return_id
            ))
            lot = db.get(InventoryLot, return_line.inventory_lot_id)
            self.assertEqual(returned.status, "inspection_pending")
            self.assertEqual(lot.quality_status, "inspection_hold")
            self.assertEqual(Decimal(lot.quantity_on_hand), Decimal("1.000"))
        journal_id = complete_sales_return_inspection(
            return_id=return_id,
            decision="restock",
            reason="Inspection passed; the roll is uncut and saleable",
        )
        self.assertIsNotNone(journal_id)
        invoice = get_sales_invoice(invoice_id)
        self.assertEqual(invoice["credited_minor"], 7500)
        self.assertEqual(invoice["outstanding_minor"], 7500)
        aging = get_customer_receivables_report(
            organization_id=organization_id,
            customer_account_id=self.customer_id,
        )
        self.assertEqual(aging["rows"][0]["outstanding_minor"], 7500)
        with db_module.session_scope() as db:
            returned = db.get(SalesReturn, return_id)
            return_line = db.scalar(select(SalesReturnLine).where(
                SalesReturnLine.sales_return_id == return_id
            ))
            lot = db.get(InventoryLot, return_line.inventory_lot_id)
            journal = db.get(JournalEntry, journal_id)
            self.assertEqual(returned.status, "accepted_restock")
            self.assertEqual(returned.credit_journal_entry_id, journal_id)
            self.assertEqual(lot.quality_status, "available")
            self.assertEqual(journal.status, "posted")
        with self.assertRaises(SalesRuleError):
            receive_sales_return(
                invoice_id=invoice_id,
                location_id=location_id,
                reason="Attempt to return more than the remaining invoiced quantity",
                lines=[{"invoice_line_id": invoice_line_id, "quantity": "2.000"}],
            )

    def test_partial_returns_prorate_discount_and_tax_without_rounding_drift(self):
        configure_customer_credit_terms(
            customer_account_id=self.customer_id,
            credit_limit_minor=10000,
            credit_currency="IRR",
            enabled=False,
        )
        account_ids = {}
        with db_module.session_scope() as db:
            organization_id = db.scalar(select(Organization.id).where(
                Organization.code == "CREDIT-TEST"
            ))
            for code, title, account_type in [
                ("AR-PR", "Receivable", "asset"),
                ("REV-PR", "Sales revenue", "revenue"),
                ("TAX-PR", "Tax payable", "liability"),
            ]:
                account = LedgerAccount(
                    organization_id=organization_id,
                    code=code,
                    title=title,
                    account_type=account_type,
                    currency="IRR",
                )
                db.add(account)
                db.flush()
                account_ids[code] = account.id
            location_id = db.scalar(select(StockLocation.id).where(
                StockLocation.organization_id == organization_id
            ))
        configure_sales_invoice_accounting(
            organization_id=organization_id,
            receivable_account_id=account_ids["AR-PR"],
            sales_revenue_account_id=account_ids["REV-PR"],
            tax_payable_account_id=account_ids["TAX-PR"],
        )
        order_id = self._new_order(order_no="ORD-RETURN-PR", qty="2", price=7500)
        confirm_sales_order(order_id=order_id)
        invoice_id = issue_sales_invoice(
            order_id=order_id,
            discount_minor=1000,
            tax_rate_bps=900,
        )
        post_sales_invoice_journal(invoice_id=invoice_id)
        with db_module.session_scope() as db:
            invoice_line_id = db.scalar(
                select(SalesInvoiceLine.id).where(SalesInvoiceLine.invoice_id == invoice_id)
            )
        return_ids = []
        for decision in ("restock", "quarantine"):
            return_id = receive_sales_return(
                invoice_id=invoice_id,
                location_id=location_id,
                reason="Partial uncut roll return",
                lines=[{"invoice_line_id": invoice_line_id, "quantity": "1.000"}],
            )
            return_ids.append(return_id)
            complete_sales_return_inspection(
                return_id=return_id,
                decision=decision,
                reason="Inspection decision recorded for partial return",
            )
        with db_module.session_scope() as db:
            returns = [db.get(SalesReturn, return_id) for return_id in return_ids]
            self.assertEqual([row.discount_minor for row in returns], [500, 500])
            self.assertEqual([row.tax_minor for row in returns], [630, 630])
            self.assertEqual([row.total_minor for row in returns], [7630, 7630])
            self.assertEqual(sum(row.total_minor for row in returns), 15260)
        invoice = get_sales_invoice(invoice_id)
        self.assertEqual(invoice["credited_minor"], 15260)
        self.assertEqual(invoice["outstanding_minor"], 0)
        self.assertEqual(invoice["status"], "credited")

    def test_invoice_rejects_discount_above_subtotal_and_invalid_rates(self):
        configure_customer_credit_terms(
            customer_account_id=self.customer_id,
            credit_limit_minor=0,
            credit_currency="IRR",
            enabled=False,
        )
        order_id = self._new_order(order_no="ORD-BAD-INVOICE", qty="1", price=5000)
        confirm_sales_order(order_id=order_id)
        with self.assertRaises(SalesRuleError):
            issue_sales_invoice(order_id=order_id, discount_minor=5001)
        with self.assertRaises(SalesRuleError):
            issue_sales_invoice(order_id=order_id, tax_rate_bps=10001)

    def test_over_limit_order_waits_for_approval_before_stock_reservation(self):
        order_id = self._new_order()
        position = evaluate_sales_order_credit(order_id)
        self.assertTrue(position["requires_approval"])
        self.assertEqual(position["projected_exposure_minor"], 15000)

        confirm_sales_order(order_id=order_id)
        with db_module.session_scope() as db:
            order = db.get(SalesOrder, order_id)
            reservations = list(db.scalars(select(InventoryReservation)))
            self.assertEqual(order.status, "pending_credit_approval")
            self.assertEqual(order.credit_approval_status, "pending")
            self.assertEqual(len(reservations), 0)

        approve_sales_order_credit(
            order_id=order_id,
            actor_user_id=None,
            reason="Manager approved a documented temporary credit exception",
        )
        confirm_sales_order(order_id=order_id)
        with db_module.session_scope() as db:
            order = db.get(SalesOrder, order_id)
            reservations = list(db.scalars(select(InventoryReservation)))
            self.assertEqual(order.status, "confirmed")
            self.assertEqual(order.credit_approval_status, "approved")
            self.assertEqual(sum(Decimal(row.quantity) for row in reservations), Decimal("2.000"))

    def test_disabled_credit_control_preserves_existing_order_flow(self):
        configure_customer_credit_terms(
            customer_account_id=self.customer_id,
            credit_limit_minor=0,
            credit_currency="IRR",
            enabled=False,
            payment_terms_days=0,
        )
        order_id = self._new_order(order_no="ORD-CASH")
        confirm_sales_order(order_id=order_id)
        with db_module.session_scope() as db:
            order = db.get(SalesOrder, order_id)
            reservations = list(db.scalars(select(InventoryReservation)))
            self.assertEqual(order.status, "confirmed")
            self.assertEqual(order.credit_approval_status, "not_required")
            self.assertEqual(sum(Decimal(row.quantity) for row in reservations), Decimal("2.000"))

    def test_exposure_aggregates_other_open_confirmed_orders(self):
        first_order = self._new_order(order_no="ORD-FIRST", qty="1", price=7000)
        confirm_sales_order(order_id=first_order)
        second_order = self._new_order(order_no="ORD-SECOND", qty="1", price=4000)
        position = evaluate_sales_order_credit(second_order)
        self.assertEqual(position["existing_exposure_minor"], 7000)
        self.assertEqual(position["projected_exposure_minor"], 11000)
        self.assertTrue(position["requires_approval"])
        confirm_sales_order(order_id=second_order)
        with db_module.session_scope() as db:
            second = db.get(SalesOrder, second_order)
            self.assertEqual(second.status, "pending_credit_approval")

    def test_currency_mismatch_requires_manual_credit_approval(self):
        order_id = self._new_order(order_no="ORD-USD", currency="USD")
        position = evaluate_sales_order_credit(order_id)
        self.assertTrue(position["currency_mismatch"])
        self.assertTrue(position["requires_approval"])
        confirm_sales_order(order_id=order_id)
        with db_module.session_scope() as db:
            order = db.get(SalesOrder, order_id)
            self.assertEqual(order.status, "pending_credit_approval")

    def test_rejected_credit_request_cannot_be_confirmed(self):
        order_id = self._new_order()
        confirm_sales_order(order_id=order_id)
        reject_sales_order_credit(
            order_id=order_id,
            actor_user_id=None,
            reason="Customer credit exposure exceeds the approved risk limit",
        )
        with self.assertRaises(SalesRuleError):
            confirm_sales_order(order_id=order_id)
        with db_module.session_scope() as db:
            order = db.get(SalesOrder, order_id)
            self.assertEqual(order.status, "credit_rejected")
            self.assertEqual(order.credit_approval_status, "rejected")


if __name__ == "__main__":
    unittest.main()
