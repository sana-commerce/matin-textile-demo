import unittest
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import sana_core.db as db_module
from sana_core.models import (
    Base, Organization, Person, SupplierAccount, SupplierBill, LedgerAccount,
    SupplierAccountingRule, SupplierPayment, JournalEntry, JournalLine,
    TreasuryCheck, TreasuryCheckTransfer, TreasuryCheckTransferEvent,
    TreasuryCheckAllocation, TreasuryCheckAllocationReversal,
)
from sana_core.treasury import (
    receive_check, create_supplier_check_transfer,
    acknowledge_supplier_check_transfer, record_supplier_check_transfer_bounce,
    record_supplier_check_transfer_clear,
)
from sana_core.finance import allocate_received_check


class ReceivedCheckSupplierTransferTests(unittest.TestCase):
    def setUp(self):
        self.previous_engine = db_module._engine
        self.previous_factory = db_module._factory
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
            org = Organization(code="TRANSFER-ORG", legal_name="Transfer Test", display_name="Transfer Test")
            person = Person(person_type="company", display_name="Supplier One")
            db.add_all([org, person])
            db.flush()
            supplier = SupplierAccount(
                organization_id=org.id, person_id=person.id, account_code="SUP-1",
                currency="IRR", is_active=True,
            )
            db.add(supplier)
            db.flush()
            bill = SupplierBill(
                organization_id=org.id, supplier_account_id=supplier.id,
                supplier_invoice_no="BILL-1", invoice_date=now,
                due_date=now + timedelta(days=30), currency="IRR",
                subtotal_minor=10000, tax_minor=0, total_minor=10000, status="posted",
            )
            payable = LedgerAccount(
                organization_id=org.id, code="2100", title="Accounts payable",
                account_type="liability", currency="IRR",
            )
            received_check_asset = LedgerAccount(
                organization_id=org.id, code="1205", title="Received checks",
                account_type="asset", currency="IRR",
            )
            expense = LedgerAccount(
                organization_id=org.id, code="5100", title="Purchases",
                account_type="expense", currency="IRR",
            )
            db.add_all([bill, payable, received_check_asset, expense])
            db.flush()
            rule = SupplierAccountingRule(
                organization_id=org.id, accounts_payable_account_id=payable.id,
                purchase_expense_account_id=expense.id,
                received_check_account_id=received_check_asset.id, is_active=True,
            )
            db.add(rule)
            self.org_id, self.supplier_id, self.bill_id = org.id, supplier.id, bill.id
            self.payable_id, self.received_asset_id = payable.id, received_check_asset.id

    def tearDown(self):
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()
        db_module._engine = self.previous_engine
        db_module._factory = self.previous_factory

    def _prepared_transfer(self):
        check_id = receive_check(
            organization_id=self.org_id, check_number="RC-001",
            amount_minor=10000,
            due_date=datetime.now(timezone.utc) + timedelta(days=10),
        )
        allocate_received_check(check_id, "supplier_bill", self.bill_id, 10000)
        transfer_id = create_supplier_check_transfer(
            check_id=check_id, supplier_account_id=self.supplier_id,
            evidence_reference="DELIVERY-001",
        )
        return check_id, transfer_id

    def test_delivery_is_not_settlement_until_supplier_acknowledges(self):
        check_id, transfer_id = self._prepared_transfer()
        with db_module.session_scope() as db:
            check = db.get(TreasuryCheck, check_id)
            transfer = db.get(TreasuryCheckTransfer, transfer_id)
            self.assertEqual(check.status, "endorsed")
            self.assertEqual(transfer.status, "delivered")
            self.assertIsNone(transfer.supplier_payment_id)
            self.assertEqual(db.query(SupplierPayment).count(), 0)
        acknowledge_supplier_check_transfer(
            transfer_id=transfer_id, evidence_reference="SUPPLIER-RECEIPT-001",
        )
        with db_module.session_scope() as db:
            transfer = db.get(TreasuryCheckTransfer, transfer_id)
            payment = db.get(SupplierPayment, transfer.supplier_payment_id)
            entry = db.get(JournalEntry, transfer.settlement_journal_entry_id)
            lines = list(db.scalars(select(JournalLine).where(JournalLine.journal_entry_id == entry.id)))
            self.assertEqual(transfer.status, "acknowledged")
            self.assertEqual(payment.status, "posted")
            self.assertEqual(payment.method, "received_check_endorsement")
            self.assertEqual(entry.status, "posted")
            self.assertEqual(sum(x.debit_minor for x in lines), 10000)
            self.assertEqual(sum(x.credit_minor for x in lines), 10000)
            self.assertEqual(len(lines), 2)
            events = list(db.scalars(select(TreasuryCheckTransferEvent).where(
                TreasuryCheckTransferEvent.transfer_id == transfer_id
            )))
            self.assertEqual([x.event_code for x in events], ["delivered", "acknowledged"])
        # Idempotent acknowledgment must not create a second payment or journal.
        acknowledge_supplier_check_transfer(transfer_id=transfer_id)
        with db_module.session_scope() as db:
            self.assertEqual(db.query(SupplierPayment).count(), 1)
            self.assertEqual(db.query(JournalEntry).filter(
                JournalEntry.source_type == "treasury_check_transfer"
            ).count(), 1)

    def test_bounce_reverses_settlement_and_reopens_payable(self):
        check_id, transfer_id = self._prepared_transfer()
        acknowledge_supplier_check_transfer(transfer_id=transfer_id)
        record_supplier_check_transfer_bounce(
            transfer_id=transfer_id, evidence_reference="BANK-RETURN-001",
            memo="Insufficient funds",
        )
        with db_module.session_scope() as db:
            transfer = db.get(TreasuryCheckTransfer, transfer_id)
            check = db.get(TreasuryCheck, check_id)
            payment = db.get(SupplierPayment, transfer.supplier_payment_id)
            original = db.get(JournalEntry, transfer.settlement_journal_entry_id)
            reversal = db.get(JournalEntry, transfer.reversal_journal_entry_id)
            reverse_lines = list(db.scalars(select(JournalLine).where(
                JournalLine.journal_entry_id == reversal.id
            )))
            self.assertEqual(transfer.status, "bounced")
            self.assertEqual(check.status, "bounced")
            self.assertEqual(check.current_custodian, "business_custody")
            self.assertEqual(check.allocation_status, "unallocated")
            self.assertEqual(payment.status, "reversed")
            self.assertEqual(original.status, "posted")
            self.assertEqual(reversal.status, "posted")
            self.assertEqual(sum(x.debit_minor for x in reverse_lines), 10000)
            self.assertEqual(sum(x.credit_minor for x in reverse_lines), 10000)
            self.assertEqual(db.query(TreasuryCheckAllocationReversal).count(), 1)
        # Repeated bank-return notification is idempotent.
        record_supplier_check_transfer_bounce(transfer_id=transfer_id)
        with db_module.session_scope() as db:
            self.assertEqual(db.query(TreasuryCheckAllocationReversal).count(), 1)
            self.assertEqual(db.query(JournalEntry).filter(
                JournalEntry.source_type == "treasury_check_transfer_bounce"
            ).count(), 1)

    def test_bank_clearance_is_separate_from_supplier_acknowledgment(self):
        check_id, transfer_id = self._prepared_transfer()
        acknowledge_supplier_check_transfer(transfer_id=transfer_id)
        record_supplier_check_transfer_clear(
            transfer_id=transfer_id, evidence_reference="BANK-CLEAR-001",
        )
        with db_module.session_scope() as db:
            transfer = db.get(TreasuryCheckTransfer, transfer_id)
            check = db.get(TreasuryCheck, check_id)
            events = list(db.scalars(select(TreasuryCheckTransferEvent).where(
                TreasuryCheckTransferEvent.transfer_id == transfer_id
            )))
            self.assertEqual(transfer.status, "cleared")
            self.assertEqual(check.status, "cleared")
            self.assertEqual(check.current_custodian, "bank")
            self.assertEqual([x.event_code for x in events],
                             ["delivered", "acknowledged", "cleared"])
        with self.assertRaises(ValueError):
            record_supplier_check_transfer_bounce(transfer_id=transfer_id)

    def test_transfer_rejects_partial_or_wrong_supplier_allocations(self):
        check_id = receive_check(
            organization_id=self.org_id, check_number="RC-PARTIAL",
            amount_minor=10000,
            due_date=datetime.now(timezone.utc) + timedelta(days=10),
        )
        allocate_received_check(check_id, "supplier_bill", self.bill_id, 7000)
        with self.assertRaises(ValueError):
            create_supplier_check_transfer(
                check_id=check_id, supplier_account_id=self.supplier_id,
            )

    def test_one_check_cannot_be_endorsed_to_multiple_suppliers(self):
        now = datetime.now(timezone.utc)
        with db_module.session_scope() as db:
            org = db.get(Organization, self.org_id)
            person = Person(person_type="company", display_name="Supplier Two")
            db.add(person)
            db.flush()
            supplier_two = SupplierAccount(
                organization_id=org.id, person_id=person.id,
                account_code="SUP-2", currency="IRR", is_active=True,
            )
            db.add(supplier_two)
            db.flush()
            bill_two = SupplierBill(
                organization_id=org.id, supplier_account_id=supplier_two.id,
                supplier_invoice_no="BILL-2", invoice_date=now,
                due_date=now + timedelta(days=30), currency="IRR",
                subtotal_minor=5000, tax_minor=0, total_minor=5000, status="posted",
            )
            db.add(bill_two)
            db.flush()
            supplier_two_id, bill_two_id = supplier_two.id, bill_two.id
        check_id = receive_check(
            organization_id=self.org_id, check_number="RC-MULTI-SUP",
            amount_minor=10000,
            due_date=datetime.now(timezone.utc) + timedelta(days=10),
        )
        allocate_received_check(check_id, "supplier_bill", self.bill_id, 5000)
        allocate_received_check(check_id, "supplier_bill", bill_two_id, 5000)
        with self.assertRaises(ValueError):
            create_supplier_check_transfer(
                check_id=check_id, supplier_account_id=self.supplier_id,
            )
        with self.assertRaises(ValueError):
            create_supplier_check_transfer(
                check_id=check_id, supplier_account_id=supplier_two_id,
            )

    def test_transfer_can_only_be_created_once_and_ack_requires_delivery(self):
        check_id, transfer_id = self._prepared_transfer()
        with self.assertRaises(ValueError):
            create_supplier_check_transfer(
                check_id=check_id, supplier_account_id=self.supplier_id,
            )
        # Acknowledgment is the only event that recognizes the payable settlement.
        acknowledge_supplier_check_transfer(transfer_id=transfer_id)
        with self.assertRaises(ValueError):
            create_supplier_check_transfer(
                check_id=check_id, supplier_account_id=self.supplier_id,
            )


if __name__ == "__main__":
    unittest.main()
