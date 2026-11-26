import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import sana_core.db as db_module
from sana_core.models import (Base, LedgerAccount, Organization, Person, SupplierAccount, SupplierBill, SupplierBillLine, SupplierPayment, SupplierCreditNote, SupplierReturn, JournalEntry, JournalLine, TreasuryCheck, StockItem, StockLocation, PurchaseOrderLine, PurchaseReceiptLine, InventoryLot, ProductionOrder, ProductionOperation, ProductionSubcontractorDispatch, SupplierAccountingRule)
from sana_core.purchasing import (create_supplier_account, create_purchase_order, receive_purchase_order, inspect_purchase_receipt, create_supplier_return, post_supplier_return)
from sana_core.payables import (
    PayablesRuleError, configure_supplier_accounting_rule, create_supplier_bill,
    get_supplier_payables_report, pay_supplier_bills, post_supplier_bill,
    schedule_supplier_check_payment, create_supplier_credit_note, post_supplier_credit_note,
)
from sana_core.treasury import create_issued_check, transition_issued_check
from sana_core.production import get_production_subcontracting_cost_summary, get_production_order_subcontracting_cost_summary


class SupplierPayablesIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.old_engine, self.old_factory = db_module._engine, db_module._factory
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        db_module._engine = self.engine
        db_module._factory = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False)
        Base.metadata.create_all(self.engine)
        with db_module.session_scope() as db:
            org = Organization(code="AP-TEST", legal_name="AP Test", display_name="AP Test")
            person = Person(person_type="company", display_name="Supplier")
            db.add_all([org, person])
            db.flush()
            self.org_id, self.person_id = org.id, person.id
            stock = StockItem(organization_id=org.id, sku="AP-RETURN-FABRIC", title="Returnable fabric", base_unit="meter")
            location = StockLocation(organization_id=org.id, code="AP-RETURN-WH", name="Return warehouse")
            db.add_all([stock, location])
            db.flush()
            self.stock_item_id, self.location_id = stock.id, location.id
            self.ap = LedgerAccount(organization_id=org.id, code="2100", title="Accounts payable", account_type="liability", currency="IRR", is_active=True)
            self.expense = LedgerAccount(organization_id=org.id, code="5100", title="Purchases", account_type="expense", currency="IRR", is_active=True)
            self.cash = LedgerAccount(organization_id=org.id, code="1010", title="Cash", account_type="asset", currency="IRR", is_active=True)
            self.bank = LedgerAccount(organization_id=org.id, code="1020", title="Bank", account_type="asset", currency="IRR", is_active=True)
            self.tax = LedgerAccount(organization_id=org.id, code="1405", title="Recoverable purchase tax", account_type="asset", currency="IRR", is_active=True)
            self.wip = LedgerAccount(organization_id=org.id, code="1305", title="Production work in progress", account_type="asset", currency="IRR", is_active=True)
            self.raw_inventory = LedgerAccount(organization_id=org.id, code="1300", title="Raw material inventory", account_type="asset", currency="IRR", is_active=True)
            db.add_all([self.ap, self.expense, self.cash, self.bank, self.tax, self.wip, self.raw_inventory])
            db.flush()
            self.ap_id, self.expense_id, self.cash_id, self.bank_id, self.tax_id, self.wip_id, self.raw_inventory_id = self.ap.id, self.expense.id, self.cash.id, self.bank.id, self.tax.id, self.wip.id, self.raw_inventory.id
        self.supplier_id = create_supplier_account(
            organization_id=self.org_id, person_id=self.person_id,
            account_code="SUP-AP", payment_terms_days=30, currency="IRR")
        configure_supplier_accounting_rule(
            organization_id=self.org_id, accounts_payable_account_id=self.ap_id,
            purchase_expense_account_id=self.expense_id, tax_receivable_account_id=self.tax_id,
            cash_account_id=self.cash_id, bank_account_id=self.bank_id)

    def tearDown(self):
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()
        db_module._engine, db_module._factory = self.old_engine, self.old_factory

    def test_subcontractor_dispatch_is_linked_to_actual_supplier_bill_and_posted_once(self):
        now = datetime.now(timezone.utc)
        with db_module.session_scope() as db:
            order = ProductionOrder(
                organization_id=self.org_id, order_no="PROD-SUB-AP-01",
                output_stock_item_id=self.stock_item_id, planned_quantity=Decimal("10"),
                base_unit="meter", status="in_progress",
            )
            db.add(order)
            db.flush()
            operation = ProductionOperation(
                production_order_id=order.id, sequence_no=1,
                operation_code="DYE", title="Dyeing", processing_type="dyeing",
                processor_person_id=self.person_id, is_outsourced=True,
                status="completed",
            )
            db.add(operation)
            source = InventoryLot(
                organization_id=self.org_id, stock_item_id=self.stock_item_id,
                location_id=self.location_id, lot_code="SUB-AP-SOURCE",
                quantity_received=Decimal("10"), quantity_on_hand=Decimal("0"),
                quantity_reserved=Decimal("0"), quality_status="available",
            )
            custody = InventoryLot(
                organization_id=self.org_id, stock_item_id=self.stock_item_id,
                location_id=self.location_id, lot_code="SUB-AP-CUSTODY",
                quantity_received=Decimal("10"), quantity_on_hand=Decimal("0"),
                quantity_reserved=Decimal("0"), quality_status="subcontractor_custody",
            )
            db.add_all([source, custody])
            db.flush()
            dispatch = ProductionSubcontractorDispatch(
                organization_id=self.org_id, production_order_id=order.id,
                operation_id=operation.id, subcontractor_person_id=self.person_id,
                source_lot_id=source.id, custody_lot_id=custody.id,
                dispatch_no="SUB-AP-DISPATCH-01", dispatched_quantity=Decimal("10"),
                returned_quantity=Decimal("10"), loss_quantity=Decimal("0"),
                service_charge_minor=50000, currency="IRR", status="reconciled",
                dispatched_at=now,
            )
            db.add(dispatch)
            db.flush()
            dispatch_id = dispatch.id

        other_person = Person(person_type="company", display_name="Different subcontractor")
        with db_module.session_scope() as db:
            db.add(other_person)
            db.flush()
            other_person_id = other_person.id
        other_supplier_id = create_supplier_account(
            organization_id=self.org_id, person_id=other_person_id,
            account_code="SUP-OTHER-SUB", payment_terms_days=15, currency="IRR",
        )
        with self.assertRaises(PayablesRuleError):
            create_supplier_bill(
                organization_id=self.org_id, supplier_account_id=other_supplier_id,
                supplier_invoice_no="SUB-INV-WRONG", invoice_date=now,
                lines=[{"description": "Dyeing service", "quantity": "1",
                        "unit_price_minor": 50000,
                        "production_subcontractor_dispatch_id": dispatch_id}],
            )

        with self.assertRaises(PayablesRuleError):
            configure_supplier_accounting_rule(
                organization_id=self.org_id, accounts_payable_account_id=self.ap_id,
                purchase_expense_account_id=self.expense_id,
                production_wip_account_id=self.expense_id,
            )
        configure_supplier_accounting_rule(
            organization_id=self.org_id, accounts_payable_account_id=self.ap_id,
            purchase_expense_account_id=self.expense_id, tax_receivable_account_id=self.tax_id,
            cash_account_id=self.cash_id, bank_account_id=self.bank_id,
            production_wip_account_id=self.wip_id,
        )
        bill_id = create_supplier_bill(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            supplier_invoice_no="SUB-INV-001", invoice_date=now,
            lines=[
                {"description": "Dyeing service — dispatch SUB-AP-DISPATCH-01",
                 "quantity": "1", "unit_price_minor": 52000,
                 "production_subcontractor_dispatch_id": dispatch_id},
                {"description": "General workshop supplies",
                 "quantity": "1", "unit_price_minor": 10000},
            ],
        )
        with db_module.session_scope() as db:
            bill_line = db.scalar(select(SupplierBillLine).where(
                SupplierBillLine.supplier_bill_id == bill_id
            ))
            self.assertEqual(bill_line.production_subcontractor_dispatch_id, dispatch_id)
            self.assertEqual(bill_line.line_total_minor, 52000)
        draft_cost_rows = get_production_subcontracting_cost_summary(
            organization_id=self.org_id,
        )
        draft_match = next(row for row in draft_cost_rows if row["dispatch_id"] == dispatch_id)
        self.assertEqual(draft_match["actual_bill_status"], "draft")
        self.assertEqual(draft_match["accounting_status"], "draft")
        journal_id = post_supplier_bill(bill_id)
        with db_module.session_scope() as db:
            bill = db.get(SupplierBill, bill_id)
            self.assertEqual(bill.status, "posted")
            self.assertEqual(bill.total_minor, 62000)
            self.assertEqual(bill.accounting_journal_entry_id, journal_id)
            journal_lines = list(db.scalars(select(JournalLine).where(
                JournalLine.journal_entry_id == journal_id
            )))
            wip_debit = sum(line.debit_minor for line in journal_lines if line.account_id == self.wip_id)
            expense_debit = sum(line.debit_minor for line in journal_lines if line.account_id == self.expense_id)
            payable_credit = sum(line.credit_minor for line in journal_lines if line.account_id == self.ap_id)
            self.assertEqual(wip_debit, 52000)
            self.assertEqual(expense_debit, 10000)
            self.assertEqual(payable_credit, 62000)
        cost_rows = get_production_subcontracting_cost_summary(
            organization_id=self.org_id,
        )
        matched = next(row for row in cost_rows if row["dispatch_id"] == dispatch_id)
        self.assertEqual(matched["service_charge_minor"], 50000)
        self.assertEqual(matched["actual_billed_minor"], 52000)
        self.assertEqual(matched["actual_bill_status"], "posted")
        self.assertEqual(matched["actual_bill_invoice_no"], "SUB-INV-001")
        self.assertEqual(matched["actual_vs_recorded_variance_minor"], 2000)
        order_cost = get_production_order_subcontracting_cost_summary(
            organization_id=self.org_id, production_order_id=matched["production_order_id"],
        )[0]
        self.assertEqual(order_cost["dispatch_count"], 1)
        self.assertEqual(order_cost["recorded_service_charge_minor"], 50000)
        self.assertEqual(order_cost["actual_invoiced_minor"], 52000)
        self.assertEqual(order_cost["posted_invoice_minor"], 52000)
        self.assertEqual(order_cost["draft_invoice_minor"], 0)
        self.assertEqual(order_cost["estimate_to_invoice_variance_minor"], 2000)
        self.assertEqual(order_cost["unbilled_dispatch_count"], 0)
        with self.assertRaises(PayablesRuleError):
            create_supplier_bill(
                organization_id=self.org_id, supplier_account_id=self.supplier_id,
                supplier_invoice_no="SUB-INV-DUPLICATE", invoice_date=now,
                lines=[{"description": "Duplicate dyeing service",
                        "quantity": "1", "unit_price_minor": 52000,
                        "production_subcontractor_dispatch_id": dispatch_id}],
            )

    def test_supplier_bill_posts_payable_and_partial_settlement(self):
        now = datetime.now(timezone.utc)
        bill_id = create_supplier_bill(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            supplier_invoice_no="INV-AP-01", invoice_date=now,
            lines=[{"description": "Fabric purchase", "quantity": "100", "unit_price_minor": 1000}],
            tax_minor=5000)
        entry_id = post_supplier_bill(bill_id)
        with db_module.session_scope() as db:
            bill = db.get(SupplierBill, bill_id)
            self.assertEqual(bill.total_minor, 105000)
            self.assertEqual(bill.status, "posted")
            self.assertEqual(bill.accounting_journal_entry_id, entry_id)
        payment_id = pay_supplier_bills(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            payment_no="PAY-AP-01", payment_date=now, method="bank_transfer",
            allocations=[{"supplier_bill_id": bill_id, "amount_minor": 40000}])
        with db_module.session_scope() as db:
            payment = db.get(SupplierPayment, payment_id)
            bill = db.get(SupplierBill, bill_id)
            self.assertEqual(payment.amount_minor, 40000)
            self.assertEqual(bill.status, "partially_paid")
        report = get_supplier_payables_report(self.org_id, now)
        self.assertEqual(report["suppliers"][0]["total_outstanding_minor"], 65000)

    def test_cannot_pay_more_than_bill_outstanding(self):
        now = datetime.now(timezone.utc)
        bill_id = create_supplier_bill(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            supplier_invoice_no="INV-AP-02", invoice_date=now,
            lines=[{"description": "Dyeing service", "quantity": "1", "unit_price_minor": 20000}])
        post_supplier_bill(bill_id)
        with self.assertRaises(PayablesRuleError):
            pay_supplier_bills(
                organization_id=self.org_id, supplier_account_id=self.supplier_id,
                payment_no="PAY-AP-02", payment_date=now, method="cash",
                allocations=[{"supplier_bill_id": bill_id, "amount_minor": 20001}])

    def test_duplicate_bill_allocations_are_rejected_cleanly(self):
        now = datetime.now(timezone.utc)
        bill_id = create_supplier_bill(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            supplier_invoice_no="INV-AP-DUP-ALLOC", invoice_date=now,
            lines=[{"description": "Fabric", "quantity": "1", "unit_price_minor": 50000}])
        post_supplier_bill(bill_id)
        with self.assertRaises(PayablesRuleError):
            pay_supplier_bills(
                organization_id=self.org_id, supplier_account_id=self.supplier_id,
                payment_no="PAY-AP-DUP-ALLOC", payment_date=now, method="cash",
                allocations=[
                    {"supplier_bill_id": bill_id, "amount_minor": 10000},
                    {"supplier_bill_id": bill_id, "amount_minor": 10000},
                ])

    def test_payable_and_expense_mappings_must_be_distinct(self):
        with self.assertRaises(PayablesRuleError):
            configure_supplier_accounting_rule(
                organization_id=self.org_id,
                accounts_payable_account_id=self.ap_id,
                purchase_expense_account_id=self.ap_id,
                cash_account_id=self.cash_id,
                bank_account_id=self.bank_id)

    def test_supplier_check_settles_only_after_bank_clearance(self):
        now = datetime.now(timezone.utc)
        bill_id = create_supplier_bill(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            supplier_invoice_no="INV-AP-CHECK", invoice_date=now,
            lines=[{"description": "Fabric", "quantity": "1", "unit_price_minor": 75000}])
        post_supplier_bill(bill_id)
        check_id = create_issued_check(
            organization_id=self.org_id, check_number="CHK-AP-001",
            amount_minor=75000, due_date=now + timedelta(days=10),
            issued_to_person_id=self.person_id)
        payment_id = schedule_supplier_check_payment(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            payment_no="PAY-AP-CHECK", check_id=check_id,
            allocations=[{"supplier_bill_id": bill_id, "amount_minor": 75000}])
        with db_module.session_scope() as db:
            payment = db.get(SupplierPayment, payment_id)
            self.assertEqual(payment.status, "pending_clear")
            self.assertIsNone(payment.accounting_journal_entry_id)
            self.assertEqual(db.get(SupplierBill, bill_id).status, "posted")
        with self.assertRaises(PayablesRuleError):
            pay_supplier_bills(
                organization_id=self.org_id, supplier_account_id=self.supplier_id,
                payment_no="PAY-AP-CASH-CONFLICT", payment_date=now, method="cash",
                allocations=[{"supplier_bill_id": bill_id, "amount_minor": 75000}])
        transition_issued_check(check_id=check_id, action="issue")
        transition_issued_check(check_id=check_id, action="present")
        with db_module.session_scope() as db:
            self.assertEqual(db.get(SupplierPayment, payment_id).status, "pending_clear")
        transition_issued_check(check_id=check_id, action="clear")
        with db_module.session_scope() as db:
            payment = db.get(SupplierPayment, payment_id)
            bill = db.get(SupplierBill, bill_id)
            check = db.get(TreasuryCheck, check_id)
            entry = db.get(JournalEntry, payment.accounting_journal_entry_id)
            self.assertEqual(payment.status, "posted")
            self.assertEqual(bill.status, "paid")
            self.assertEqual(check.status, "cleared")
            self.assertEqual(entry.source_type, "supplier_check_clearance")

    def test_bounced_supplier_check_releases_reserved_bill_balance(self):
        now = datetime.now(timezone.utc)
        bill_id = create_supplier_bill(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            supplier_invoice_no="INV-AP-BOUNCE", invoice_date=now,
            lines=[{"description": "Yarn", "quantity": "1", "unit_price_minor": 30000}])
        post_supplier_bill(bill_id)
        check_id = create_issued_check(
            organization_id=self.org_id, check_number="CHK-AP-BOUNCE",
            amount_minor=30000, due_date=now + timedelta(days=5),
            issued_to_person_id=self.person_id)
        payment_id = schedule_supplier_check_payment(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            payment_no="PAY-AP-BOUNCE", check_id=check_id,
            allocations=[{"supplier_bill_id": bill_id, "amount_minor": 30000}])
        transition_issued_check(check_id=check_id, action="issue")
        transition_issued_check(check_id=check_id, action="present")
        transition_issued_check(check_id=check_id, action="bounce")
        with db_module.session_scope() as db:
            self.assertEqual(db.get(SupplierPayment, payment_id).status, "cancelled")
            self.assertEqual(db.get(SupplierBill, bill_id).status, "posted")
        cash_payment_id = pay_supplier_bills(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            payment_no="PAY-AP-BOUNCE-CASH", payment_date=now, method="cash",
            allocations=[{"supplier_bill_id": bill_id, "amount_minor": 30000}])
        with db_module.session_scope() as db:
            self.assertEqual(db.get(SupplierPayment, cash_payment_id).status, "posted")
            self.assertEqual(db.get(SupplierBill, bill_id).status, "paid")

    def test_bill_invoice_number_is_unique_per_supplier(self):
        now = datetime.now(timezone.utc)
        kwargs = dict(organization_id=self.org_id, supplier_account_id=self.supplier_id,
            supplier_invoice_no="DUPLICATE", invoice_date=now,
            lines=[{"description": "Material", "quantity": "1", "unit_price_minor": 100}])
        create_supplier_bill(**kwargs)
        with self.assertRaises(Exception):
            create_supplier_bill(**kwargs)


    def test_supplier_credit_note_reduces_payable_and_aging_without_double_counting(self):
        now = datetime.now(timezone.utc)
        bill_id = create_supplier_bill(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            supplier_invoice_no="INV-AP-CREDIT", invoice_date=now,
            lines=[{"description": "Defective fabric", "quantity": "100", "unit_price_minor": 1000}],
            tax_minor=5000)
        post_supplier_bill(bill_id)
        pay_supplier_bills(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            payment_no="PAY-AP-CREDIT-PART", payment_date=now, method="bank_transfer",
            allocations=[{"supplier_bill_id": bill_id, "amount_minor": 40000}])
        note_id = create_supplier_credit_note(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            supplier_bill_id=bill_id, credit_note_no="CN-AP-001", issued_at=now,
            subtotal_minor=15000, tax_minor=5000, memo="Return of defective fabric")
        entry_id = post_supplier_credit_note(note_id)
        self.assertEqual(post_supplier_credit_note(note_id), entry_id)
        with db_module.session_scope() as db:
            note = db.get(SupplierCreditNote, note_id)
            bill = db.get(SupplierBill, bill_id)
            entry = db.get(JournalEntry, entry_id)
            lines = list(db.scalars(select(JournalLine).where(JournalLine.journal_entry_id == entry_id)))
            self.assertEqual(note.status, "posted")
            self.assertEqual(note.total_minor, 20000)
            self.assertEqual(bill.status, "partially_paid")
            self.assertEqual(sum(x.debit_minor for x in lines), 20000)
            self.assertEqual(sum(x.credit_minor for x in lines), 20000)
            self.assertEqual(entry.source_type, "supplier_credit_note")
        report = get_supplier_payables_report(self.org_id, now)
        self.assertEqual(report["suppliers"][0]["total_outstanding_minor"], 45000)
        with self.assertRaises(PayablesRuleError):
            create_supplier_credit_note(
                organization_id=self.org_id, supplier_account_id=self.supplier_id,
                supplier_bill_id=bill_id, credit_note_no="CN-AP-OVER",
                issued_at=now, subtotal_minor=46000)

    def test_supplier_credit_note_cannot_consume_balance_reserved_by_pending_check(self):
        now = datetime.now(timezone.utc)
        bill_id = create_supplier_bill(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            supplier_invoice_no="INV-AP-CREDIT-CHECK", invoice_date=now,
            lines=[{"description": "Fabric", "quantity": "1", "unit_price_minor": 50000}])
        post_supplier_bill(bill_id)
        check_id = create_issued_check(
            organization_id=self.org_id, check_number="CHK-AP-CREDIT-CHECK",
            amount_minor=30000, due_date=now + timedelta(days=5),
            issued_to_person_id=self.person_id)
        schedule_supplier_check_payment(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            payment_no="PAY-AP-CREDIT-CHECK", check_id=check_id,
            allocations=[{"supplier_bill_id": bill_id, "amount_minor": 30000}])
        with self.assertRaises(PayablesRuleError):
            create_supplier_credit_note(
                organization_id=self.org_id, supplier_account_id=self.supplier_id,
                supplier_bill_id=bill_id, credit_note_no="CN-AP-CHECK-OVER",
                issued_at=now, subtotal_minor=20001)



    def test_return_to_supplier_credit_note_matches_exact_order_and_reduces_payable(self):
        now = datetime.now(timezone.utc)
        order_id = create_purchase_order(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            order_no="PO-AP-RETURN-E2E",
            lines=[{"stock_item_id": self.stock_item_id, "quantity": "10", "unit_price_minor": 1000}],
        )
        with db_module.session_scope() as db:
            po_line_id = db.scalar(select(PurchaseOrderLine.id).where(
                PurchaseOrderLine.purchase_order_id == order_id))
        receipt_id = receive_purchase_order(
            purchase_order_id=order_id, location_id=self.location_id,
            receipt_no="GRN-AP-RETURN-E2E",
            lines=[{"purchase_order_line_id": po_line_id, "quantity": "10", "lot_code": "ROLL-AP-RETURN-E2E"}],
        )
        with db_module.session_scope() as db:
            receipt_line = db.scalar(select(PurchaseReceiptLine).where(
                PurchaseReceiptLine.receipt_id == receipt_id))
            receipt_line_id, lot_id = receipt_line.id, receipt_line.inventory_lot_id
        inspect_purchase_receipt(
            receipt_id=receipt_id,
            decisions=[{"receipt_line_id": receipt_line_id, "outcome": "accepted"}],
        )
        return_id = create_supplier_return(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            return_no="SR-AP-RETURN-E2E",
            lines=[{"inventory_lot_id": lot_id, "quantity": "2", "reason": "Defective fabric"}],
        )
        post_supplier_return(return_id)
        bill_id = create_supplier_bill(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            supplier_invoice_no="INV-AP-RETURN-E2E", invoice_date=now,
            purchase_order_id=order_id,
            lines=[{"description": "Returnable fabric", "quantity": "10",
                    "unit_price_minor": 1200, "purchase_order_line_id": po_line_id}],
        )
        post_supplier_bill(bill_id)
        other_order_id = create_purchase_order(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            order_no="PO-AP-RETURN-OTHER",
            lines=[{"stock_item_id": self.stock_item_id, "quantity": "5", "unit_price_minor": 1000}],
        )
        with db_module.session_scope() as db:
            other_po_line_id = db.scalar(select(PurchaseOrderLine.id).where(
                PurchaseOrderLine.purchase_order_id == other_order_id))
        other_receipt_id = receive_purchase_order(
            purchase_order_id=other_order_id, location_id=self.location_id,
            receipt_no="GRN-AP-RETURN-OTHER",
            lines=[{"purchase_order_line_id": other_po_line_id, "quantity": "5", "lot_code": "ROLL-AP-RETURN-OTHER"}],
        )
        with db_module.session_scope() as db:
            other_receipt_line = db.scalar(select(PurchaseReceiptLine).where(
                PurchaseReceiptLine.receipt_id == other_receipt_id))
            other_receipt_line_id, other_lot_id = other_receipt_line.id, other_receipt_line.inventory_lot_id
        inspect_purchase_receipt(
            receipt_id=other_receipt_id,
            decisions=[{"receipt_line_id": other_receipt_line_id, "outcome": "accepted"}],
        )
        other_return_id = create_supplier_return(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            return_no="SR-AP-RETURN-OTHER",
            lines=[{"inventory_lot_id": other_lot_id, "quantity": "1", "reason": "Wrong-order test"}],
        )
        post_supplier_return(other_return_id)
        with self.assertRaises(PayablesRuleError):
            create_supplier_credit_note(
                organization_id=self.org_id, supplier_account_id=self.supplier_id,
                supplier_bill_id=bill_id, supplier_return_id=other_return_id,
                credit_note_no="CN-AP-WRONG-ORDER", issued_at=now,
                subtotal_minor=1000,
            )
        with self.assertRaises(PayablesRuleError):
            create_supplier_credit_note(
                organization_id=self.org_id, supplier_account_id=self.supplier_id,
                supplier_bill_id=bill_id, supplier_return_id=return_id,
                credit_note_no="CN-AP-RETURN-OVER", issued_at=now,
                subtotal_minor=2401, memo="Overstated return credit",
            )
        note_id = create_supplier_credit_note(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            supplier_bill_id=bill_id, supplier_return_id=return_id,
            credit_note_no="CN-AP-RETURN-E2E", issued_at=now,
            subtotal_minor=2400, memo="Credit for two returned meters",
        )
        entry_id = post_supplier_credit_note(note_id)
        self.assertEqual(post_supplier_credit_note(note_id), entry_id)
        with db_module.session_scope() as db:
            self.assertEqual(db.get(InventoryLot, lot_id).quantity_on_hand, 8)
            self.assertEqual(db.get(SupplierReturn, return_id).status, "posted")
            self.assertEqual(db.get(SupplierCreditNote, note_id).status, "posted")
            self.assertEqual(db.get(SupplierBill, bill_id).status, "partially_paid")
        report = get_supplier_payables_report(self.org_id, now)
        self.assertEqual(report["suppliers"][0]["total_outstanding_minor"], 9600)



    def test_supplier_bill_rejects_duplicate_purchase_order_line(self):
        now = datetime.now(timezone.utc)
        order_id = create_purchase_order(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            order_no="PO-AP-DUP-BILL-LINE",
            lines=[{"stock_item_id": self.stock_item_id, "quantity": "5", "unit_price_minor": 1000}],
        )
        with db_module.session_scope() as db:
            po_line_id = db.scalar(select(PurchaseOrderLine.id).where(
                PurchaseOrderLine.purchase_order_id == order_id))
        receive_purchase_order(
            purchase_order_id=order_id, location_id=self.location_id,
            receipt_no="GRN-AP-DUP-BILL-LINE",
            lines=[{"purchase_order_line_id": po_line_id, "quantity": "5",
                    "lot_code": "ROLL-AP-DUP-BILL-LINE"}],
        )
        with self.assertRaises(PayablesRuleError):
            create_supplier_bill(
                organization_id=self.org_id, supplier_account_id=self.supplier_id,
                supplier_invoice_no="INV-AP-DUP-BILL-LINE", invoice_date=now,
                purchase_order_id=order_id,
                lines=[
                    {"description": "First fragment", "quantity": "1",
                     "unit_price_minor": 1000, "purchase_order_line_id": po_line_id},
                    {"description": "Duplicate fragment", "quantity": "1",
                     "unit_price_minor": 1000, "purchase_order_line_id": po_line_id},
                ],
            )
        with db_module.session_scope() as db:
            self.assertIsNone(db.scalar(select(SupplierBill.id).where(
                SupplierBill.supplier_invoice_no == "INV-AP-DUP-BILL-LINE")))

    def test_return_from_unbilled_line_of_same_order_cannot_credit_bill(self):
        now = datetime.now(timezone.utc)
        with db_module.session_scope() as db:
            second_stock = StockItem(
                organization_id=self.org_id, sku="AP-RETURN-UNBILLED",
                title="Unbilled fabric", base_unit="meter",
            )
            db.add(second_stock)
            db.flush()
            second_stock_id = second_stock.id
        order_id = create_purchase_order(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            order_no="PO-AP-UNBILLED-LINE",
            lines=[
                {"stock_item_id": self.stock_item_id, "quantity": "5", "unit_price_minor": 1000},
                {"stock_item_id": second_stock_id, "quantity": "5", "unit_price_minor": 2000},
            ],
        )
        with db_module.session_scope() as db:
            po_lines = list(db.scalars(select(PurchaseOrderLine).where(
                PurchaseOrderLine.purchase_order_id == order_id)))
            line_by_stock = {line.stock_item_id: line.id for line in po_lines}
        receipt_id = receive_purchase_order(
            purchase_order_id=order_id, location_id=self.location_id,
            receipt_no="GRN-AP-UNBILLED-LINE",
            lines=[
                {"purchase_order_line_id": line_by_stock[self.stock_item_id],
                 "quantity": "5", "lot_code": "ROLL-AP-BILLED-LINE"},
                {"purchase_order_line_id": line_by_stock[second_stock_id],
                 "quantity": "5", "lot_code": "ROLL-AP-UNBILLED-LINE"},
            ],
        )
        with db_module.session_scope() as db:
            receipt_lines = list(db.scalars(select(PurchaseReceiptLine).where(
                PurchaseReceiptLine.receipt_id == receipt_id)))
            by_line = {line.purchase_order_line_id: line for line in receipt_lines}
        inspect_purchase_receipt(
            receipt_id=receipt_id,
            decisions=[{"receipt_line_id": line.id, "outcome": "accepted"}
                       for line in receipt_lines],
        )
        unbilled_lot_id = by_line[line_by_stock[second_stock_id]].inventory_lot_id
        return_id = create_supplier_return(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            return_no="SR-AP-UNBILLED-LINE",
            lines=[{"inventory_lot_id": unbilled_lot_id, "quantity": "1",
                    "reason": "Unbilled line return"}],
        )
        post_supplier_return(return_id)
        bill_id = create_supplier_bill(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            supplier_invoice_no="INV-AP-ONLY-FIRST-LINE", invoice_date=now,
            purchase_order_id=order_id,
            lines=[{"description": "Only billed first line", "quantity": "5",
                    "unit_price_minor": 1000,
                    "purchase_order_line_id": line_by_stock[self.stock_item_id]}],
        )
        post_supplier_bill(bill_id)
        with self.assertRaises(PayablesRuleError):
            create_supplier_credit_note(
                organization_id=self.org_id, supplier_account_id=self.supplier_id,
                supplier_bill_id=bill_id, supplier_return_id=return_id,
                credit_note_no="CN-AP-UNBILLED-LINE", issued_at=now,
                subtotal_minor=2000,
            )

    def test_credit_note_rejects_orphan_return_without_bill_purchase_order_traceability(self):
        now = datetime.now(timezone.utc)
        bill_id = create_supplier_bill(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            supplier_invoice_no="INV-AP-RETURN-LINK", invoice_date=now,
            lines=[{"description": "Fabric returned", "quantity": "10", "unit_price_minor": 1000}])
        post_supplier_bill(bill_id)
        with db_module.session_scope() as db:
            orphan_return = SupplierReturn(
                organization_id=self.org_id, supplier_account_id=self.supplier_id,
                return_no="SR-ORPHAN-LINK", returned_at=now, status="posted")
            db.add(orphan_return)
            db.flush()
            return_id = orphan_return.id
        with self.assertRaises(PayablesRuleError):
            create_supplier_credit_note(
                organization_id=self.org_id, supplier_account_id=self.supplier_id,
                supplier_bill_id=bill_id, supplier_return_id=return_id,
                credit_note_no="CN-ORPHAN-LINK", issued_at=now, subtotal_minor=1000)


    def test_production_output_account_mappings_validate_and_persist(self):
        with db_module.session_scope() as db:
            finished = LedgerAccount(
                organization_id=self.org_id, code="1306",
                title="Finished goods inventory", account_type="asset",
                currency="IRR", is_active=True)
            waste = LedgerAccount(
                organization_id=self.org_id, code="5205",
                title="Production waste expense", account_type="expense",
                currency="IRR", is_active=True)
            db.add_all([finished, waste])
            db.flush()
            finished_id, waste_id = finished.id, waste.id

        configure_supplier_accounting_rule(
            organization_id=self.org_id,
            accounts_payable_account_id=self.ap_id,
            purchase_expense_account_id=self.expense_id,
            production_wip_account_id=self.wip_id,
            finished_goods_inventory_account_id=finished_id,
            production_waste_expense_account_id=waste_id,
        )
        with db_module.session_scope() as db:
            rule = db.scalar(select(SupplierAccountingRule).where(
                SupplierAccountingRule.organization_id == self.org_id))
            self.assertEqual(rule.finished_goods_inventory_account_id, finished_id)
            self.assertEqual(rule.production_waste_expense_account_id, waste_id)

        with self.assertRaises(PayablesRuleError):
            configure_supplier_accounting_rule(
                organization_id=self.org_id,
                accounts_payable_account_id=self.ap_id,
                purchase_expense_account_id=self.expense_id,
                production_wip_account_id=self.wip_id,
                finished_goods_inventory_account_id=self.expense_id,
            )


    def test_received_accepted_goods_bill_posts_to_raw_material_inventory(self):
        now = datetime.now(timezone.utc)
        configure_supplier_accounting_rule(
            organization_id=self.org_id,
            accounts_payable_account_id=self.ap_id,
            purchase_expense_account_id=self.expense_id,
            raw_material_inventory_account_id=self.raw_inventory_id,
            production_wip_account_id=self.wip_id,
        )
        order_id = create_purchase_order(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            order_no="PO-RAW-ASSET-01",
            lines=[{"stock_item_id": self.stock_item_id, "quantity": "5", "unit_price_minor": 1200}],
        )
        with db_module.session_scope() as db:
            po_line_id = db.scalar(select(PurchaseOrderLine.id).where(
                PurchaseOrderLine.purchase_order_id == order_id))
        receipt_id = receive_purchase_order(
            purchase_order_id=order_id, location_id=self.location_id,
            receipt_no="GRN-RAW-ASSET-01",
            lines=[{"purchase_order_line_id": po_line_id, "quantity": "5", "lot_code": "RAW-ASSET-ROLL-01"}],
        )
        with db_module.session_scope() as db:
            receipt_line = db.scalar(select(PurchaseReceiptLine).where(
                PurchaseReceiptLine.receipt_id == receipt_id))
            receipt_line_id = receipt_line.id
        inspect_purchase_receipt(
            receipt_id=receipt_id,
            decisions=[{"receipt_line_id": receipt_line_id, "outcome": "accepted"}],
        )
        bill_id = create_supplier_bill(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            supplier_invoice_no="INV-RAW-ASSET-01", invoice_date=now,
            purchase_order_id=order_id,
            lines=[{"description": "Accepted fabric", "quantity": "5",
                    "unit_price_minor": 1200, "purchase_order_line_id": po_line_id}],
        )
        journal_id = post_supplier_bill(bill_id)
        with db_module.session_scope() as db:
            lines = list(db.scalars(select(JournalLine).where(
                JournalLine.journal_entry_id == journal_id)))
            self.assertEqual(sum(x.debit_minor for x in lines if x.account_id == self.raw_inventory_id), 6000)
            self.assertEqual(sum(x.debit_minor for x in lines if x.account_id == self.expense_id), 0)
            self.assertEqual(sum(x.credit_minor for x in lines if x.account_id == self.ap_id), 6000)

    def test_raw_material_capitalization_rejects_unaccepted_receipt(self):
        now = datetime.now(timezone.utc)
        configure_supplier_accounting_rule(
            organization_id=self.org_id,
            accounts_payable_account_id=self.ap_id,
            purchase_expense_account_id=self.expense_id,
            raw_material_inventory_account_id=self.raw_inventory_id,
            production_wip_account_id=self.wip_id,
        )
        order_id = create_purchase_order(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            order_no="PO-RAW-HOLD-01",
            lines=[{"stock_item_id": self.stock_item_id, "quantity": "2", "unit_price_minor": 900}],
        )
        with db_module.session_scope() as db:
            po_line_id = db.scalar(select(PurchaseOrderLine.id).where(
                PurchaseOrderLine.purchase_order_id == order_id))
        receipt_id = receive_purchase_order(
            purchase_order_id=order_id, location_id=self.location_id,
            receipt_no="GRN-RAW-HOLD-01",
            lines=[{"purchase_order_line_id": po_line_id, "quantity": "2", "lot_code": "RAW-HOLD-ROLL-01"}],
        )
        bill_id = create_supplier_bill(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            supplier_invoice_no="INV-RAW-HOLD-01", invoice_date=now,
            purchase_order_id=order_id,
            lines=[{"description": "Uninspected fabric", "quantity": "2",
                    "unit_price_minor": 900, "purchase_order_line_id": po_line_id}],
        )
        with self.assertRaises(PayablesRuleError):
            post_supplier_bill(bill_id)


    def test_purchase_price_variance_is_separate_from_inventory_value(self):
        now = datetime.now(timezone.utc)
        with db_module.session_scope() as db:
            variance = LedgerAccount(
                organization_id=self.org_id, code="5190",
                title="Purchase price variance", account_type="expense",
                currency="IRR", is_active=True,
            )
            db.add(variance)
            db.flush()
            variance_id = variance.id
        configure_supplier_accounting_rule(
            organization_id=self.org_id,
            accounts_payable_account_id=self.ap_id,
            purchase_expense_account_id=self.expense_id,
            raw_material_inventory_account_id=self.raw_inventory_id,
            purchase_price_variance_account_id=variance_id,
            production_wip_account_id=self.wip_id,
        )
        order_id = create_purchase_order(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            order_no="PO-PRICE-VAR-01",
            lines=[{"stock_item_id": self.stock_item_id, "quantity": "5", "unit_price_minor": 1200}],
        )
        with db_module.session_scope() as db:
            po_line_id = db.scalar(select(PurchaseOrderLine.id).where(
                PurchaseOrderLine.purchase_order_id == order_id))
        receipt_id = receive_purchase_order(
            purchase_order_id=order_id, location_id=self.location_id,
            receipt_no="GRN-PRICE-VAR-01",
            lines=[{"purchase_order_line_id": po_line_id, "quantity": "5", "lot_code": "PRICE-VAR-ROLL-01"}],
        )
        with db_module.session_scope() as db:
            receipt_line_id = db.scalar(select(PurchaseReceiptLine.id).where(
                PurchaseReceiptLine.receipt_id == receipt_id))
        inspect_purchase_receipt(
            receipt_id=receipt_id,
            decisions=[{"receipt_line_id": receipt_line_id, "outcome": "accepted"}],
        )
        bill_id = create_supplier_bill(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            supplier_invoice_no="INV-PRICE-VAR-01", invoice_date=now,
            purchase_order_id=order_id,
            lines=[{"description": "Fabric with supplier price increase",
                    "quantity": "5", "unit_price_minor": 1300,
                    "purchase_order_line_id": po_line_id}],
        )
        journal_id = post_supplier_bill(bill_id)
        self.assertEqual(post_supplier_bill(bill_id), journal_id)
        with db_module.session_scope() as db:
            lines = list(db.scalars(select(JournalLine).where(
                JournalLine.journal_entry_id == journal_id)))
            self.assertEqual(sum(x.debit_minor for x in lines if x.account_id == self.raw_inventory_id), 6000)
            self.assertEqual(sum(x.debit_minor for x in lines if x.account_id == variance_id), 500)
            self.assertEqual(sum(x.credit_minor for x in lines if x.account_id == self.ap_id), 6500)


if __name__ == "__main__":
    unittest.main()
