import unittest
from datetime import datetime, timedelta, timezone
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import sana_core.db as db_module
from sana_core.models import Base, LedgerAccount, Organization, Person, SupplierAccount, SupplierBill, SupplierPayment, SupplierCreditNote, SupplierReturn, JournalEntry, JournalLine, TreasuryCheck
from sana_core.purchasing import create_supplier_account
from sana_core.payables import (
    PayablesRuleError, configure_supplier_accounting_rule, create_supplier_bill,
    get_supplier_payables_report, pay_supplier_bills, post_supplier_bill,
    schedule_supplier_check_payment, create_supplier_credit_note, post_supplier_credit_note,
)
from sana_core.treasury import create_issued_check, transition_issued_check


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
            self.ap = LedgerAccount(organization_id=org.id, code="2100", title="Accounts payable", account_type="liability", currency="IRR", is_active=True)
            self.expense = LedgerAccount(organization_id=org.id, code="5100", title="Purchases", account_type="expense", currency="IRR", is_active=True)
            self.cash = LedgerAccount(organization_id=org.id, code="1010", title="Cash", account_type="asset", currency="IRR", is_active=True)
            self.bank = LedgerAccount(organization_id=org.id, code="1020", title="Bank", account_type="asset", currency="IRR", is_active=True)
            self.tax = LedgerAccount(organization_id=org.id, code="1405", title="Recoverable purchase tax", account_type="asset", currency="IRR", is_active=True)
            db.add_all([self.ap, self.expense, self.cash, self.bank, self.tax])
            db.flush()
            self.ap_id, self.expense_id, self.cash_id, self.bank_id, self.tax_id = self.ap.id, self.expense.id, self.cash.id, self.bank.id, self.tax.id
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


    def test_credit_note_can_be_linked_only_to_posted_return_of_same_supplier(self):
        now = datetime.now(timezone.utc)
        bill_id = create_supplier_bill(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            supplier_invoice_no="INV-AP-RETURN-LINK", invoice_date=now,
            lines=[{"description": "Fabric returned", "quantity": "10", "unit_price_minor": 1000}])
        post_supplier_bill(bill_id)
        with db_module.session_scope() as db:
            draft_return = SupplierReturn(
                organization_id=self.org_id, supplier_account_id=self.supplier_id,
                return_no="SR-DRAFT-LINK", returned_at=now, status="draft")
            posted_return = SupplierReturn(
                organization_id=self.org_id, supplier_account_id=self.supplier_id,
                return_no="SR-POSTED-LINK", returned_at=now, status="posted")
            db.add_all([draft_return, posted_return])
            db.flush()
            draft_id, posted_id = draft_return.id, posted_return.id
        with self.assertRaises(PayablesRuleError):
            create_supplier_credit_note(
                organization_id=self.org_id, supplier_account_id=self.supplier_id,
                supplier_bill_id=bill_id, supplier_return_id=draft_id,
                credit_note_no="CN-DRAFT-LINK", issued_at=now, subtotal_minor=1000)
        note_id = create_supplier_credit_note(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            supplier_bill_id=bill_id, supplier_return_id=posted_id,
            credit_note_no="CN-POSTED-LINK", issued_at=now, subtotal_minor=1000)
        with db_module.session_scope() as db:
            self.assertEqual(db.get(SupplierCreditNote, note_id).supplier_return_id, posted_id)


if __name__ == "__main__":
    unittest.main()
