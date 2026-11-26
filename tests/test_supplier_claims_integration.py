import unittest
from datetime import datetime, timezone
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import sana_core.db as db_module
from sana_core.models import (
    Base, Organization, Person, StockItem, StockLocation, LedgerAccount,
    PurchaseOrderLine, PurchaseReceiptLine, SupplierBill, SupplierClaim,
    SupplierClaimEvidence, SupplierClaimActivity, SupplierCreditNote,
)
from sana_core.purchasing import (
    create_supplier_account, create_purchase_order, receive_purchase_order,
    inspect_purchase_receipt,
)
from sana_core.payables import (
    configure_supplier_accounting_rule, create_supplier_bill, post_supplier_bill,
    create_supplier_credit_note, post_supplier_credit_note,
)
from sana_core.supplier_claims import (
    SupplierClaimRuleError, create_supplier_claim, add_supplier_claim_evidence,
    record_supplier_claim_communication, transition_supplier_claim,
    settle_supplier_claim, get_supplier_claim_follow_ups,
)


class SupplierClaimIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.old_engine, self.old_factory = db_module._engine, db_module._factory
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        db_module._engine = self.engine
        db_module._factory = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False)
        Base.metadata.create_all(self.engine)
        with db_module.session_scope() as db:
            org = Organization(code="CLAIM-TEST", legal_name="Claim Test", display_name="Claim Test")
            supplier_person = Person(person_type="company", display_name="Supplier")
            db.add_all([org, supplier_person])
            db.flush()
            self.org_id, self.person_id = org.id, supplier_person.id
            stock = StockItem(organization_id=org.id, sku="CLAIM-FABRIC", title="Claim fabric", base_unit="meter")
            location = StockLocation(organization_id=org.id, code="CLAIM-WH", name="Claim warehouse")
            ap = LedgerAccount(organization_id=org.id, code="2100", title="Accounts payable", account_type="liability", currency="IRR", is_active=True)
            expense = LedgerAccount(organization_id=org.id, code="5100", title="Purchases", account_type="expense", currency="IRR", is_active=True)
            tax = LedgerAccount(organization_id=org.id, code="1405", title="Recoverable tax", account_type="asset", currency="IRR", is_active=True)
            db.add_all([stock, location, ap, expense, tax])
            db.flush()
            self.stock_id, self.location_id = stock.id, location.id
            self.ap_id, self.expense_id, self.tax_id = ap.id, expense.id, tax.id
        self.supplier_id = create_supplier_account(
            organization_id=self.org_id, person_id=self.person_id,
            account_code="SUP-CLAIM", payment_terms_days=30, currency="IRR",
        )
        configure_supplier_accounting_rule(
            organization_id=self.org_id, accounts_payable_account_id=self.ap_id,
            purchase_expense_account_id=self.expense_id, tax_receivable_account_id=self.tax_id,
        )
        self.order_id = create_purchase_order(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            order_no="PO-CLAIM-01",
            lines=[{"stock_item_id": self.stock_id, "quantity": "5", "unit_price_minor": 1000}],
        )
        with db_module.session_scope() as db:
            self.po_line_id = db.scalar(select(PurchaseOrderLine.id).where(
                PurchaseOrderLine.purchase_order_id == self.order_id))
        self.receipt_id = receive_purchase_order(
            purchase_order_id=self.order_id, location_id=self.location_id,
            receipt_no="GRN-CLAIM-01",
            lines=[{"purchase_order_line_id": self.po_line_id, "quantity": "5", "lot_code": "CLAIM-ROLL-01"}],
        )
        with db_module.session_scope() as db:
            receipt_line = db.scalar(select(PurchaseReceiptLine).where(
                PurchaseReceiptLine.receipt_id == self.receipt_id))
            self.receipt_line_id = receipt_line.id
        inspect_purchase_receipt(
            receipt_id=self.receipt_id,
            decisions=[{"receipt_line_id": self.receipt_line_id, "outcome": "accepted"}],
        )

    def tearDown(self):
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()
        db_module._engine, db_module._factory = self.old_engine, self.old_factory

    def test_claim_evidence_correspondence_and_decision_are_auditable(self):
        now = datetime.now(timezone.utc)
        claim_id = create_supplier_claim(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            purchase_order_id=self.order_id, purchase_receipt_id=self.receipt_id,
            claim_no="CLM-QUALITY-01", claim_type="quality_defect",
            description="Color variation found during cutting inspection.",
            requested_amount_minor=2000, reported_at=now,
        )
        evidence_id = add_supplier_claim_evidence(
            claim_id=claim_id, evidence_type="photo", title="Color variation photos",
            storage_key="claims/CLM-QUALITY-01/photos/inspection-01.jpg",
            content_sha256="a" * 64, note="Three photographs from inspection.",
        )
        communication_id = record_supplier_claim_communication(
            claim_id=claim_id, direction="outbound", channel="email",
            subject="Quality claim notification",
            body="Sent defect details and evidence references to the supplier.",
            next_follow_up_at=now,
        )
        due = get_supplier_claim_follow_ups(self.org_id, as_of=now)
        self.assertEqual([item["claim_id"] for item in due], [claim_id])
        transition_supplier_claim(claim_id=claim_id, target_status="submitted")
        with self.assertRaises(SupplierClaimRuleError):
            transition_supplier_claim(
                claim_id=claim_id, target_status="accepted",
                approved_amount_minor=2001, resolution="Over the request amount",
            )
        transition_supplier_claim(
            claim_id=claim_id, target_status="partially_accepted",
            approved_amount_minor=1000, resolution="Supplier accepted half of the claim.",
        )
        with db_module.session_scope() as db:
            claim = db.get(SupplierClaim, claim_id)
            self.assertEqual(claim.status, "partially_accepted")
            self.assertEqual(claim.approved_amount_minor, 1000)
            self.assertIsNotNone(db.get(SupplierClaimEvidence, evidence_id))
            self.assertIsNotNone(db.get(SupplierClaimActivity, communication_id))
            self.assertGreaterEqual(len(list(db.scalars(select(SupplierClaimActivity).where(
                SupplierClaimActivity.supplier_claim_id == claim_id)))), 4)

    def test_claim_settlement_requires_posted_matching_credit_note(self):
        now = datetime.now(timezone.utc)
        bill_id = create_supplier_bill(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            supplier_invoice_no="INV-CLAIM-01", invoice_date=now,
            purchase_order_id=self.order_id,
            lines=[{"description": "Claim fabric", "quantity": "5",
                    "unit_price_minor": 1000, "purchase_order_line_id": self.po_line_id}],
        )
        post_supplier_bill(bill_id)
        claim_id = create_supplier_claim(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            purchase_order_id=self.order_id, purchase_receipt_id=self.receipt_id,
            supplier_bill_id=bill_id, claim_no="CLM-SETTLE-01",
            claim_type="quality_defect", description="Accepted quality claim.",
            requested_amount_minor=1500, reported_at=now,
        )
        transition_supplier_claim(claim_id=claim_id, target_status="submitted")
        transition_supplier_claim(
            claim_id=claim_id, target_status="accepted",
            approved_amount_minor=1000, resolution="Full claim accepted.",
        )
        note_id = create_supplier_credit_note(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            supplier_bill_id=bill_id, credit_note_no="CN-CLAIM-01",
            issued_at=now, subtotal_minor=1000,
        )
        with self.assertRaises(SupplierClaimRuleError):
            settle_supplier_claim(claim_id=claim_id, supplier_credit_note_id=note_id)
        post_supplier_credit_note(note_id)
        settle_supplier_claim(claim_id=claim_id, supplier_credit_note_id=note_id)
        settle_supplier_claim(claim_id=claim_id, supplier_credit_note_id=note_id)
        with db_module.session_scope() as db:
            claim = db.get(SupplierClaim, claim_id)
            self.assertEqual(claim.status, "settled")
            self.assertEqual(claim.supplier_credit_note_id, note_id)
            self.assertEqual(db.get(SupplierCreditNote, note_id).status, "posted")

    def test_claim_rejects_bill_from_another_purchase_order(self):
        now = datetime.now(timezone.utc)
        other_order_id = create_purchase_order(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            order_no="PO-CLAIM-OTHER",
            lines=[{"stock_item_id": self.stock_id, "quantity": "1", "unit_price_minor": 1000}],
        )
        with db_module.session_scope() as db:
            other_po_line_id = db.scalar(select(PurchaseOrderLine.id).where(
                PurchaseOrderLine.purchase_order_id == other_order_id))
        receive_purchase_order(
            purchase_order_id=other_order_id, location_id=self.location_id,
            receipt_no="GRN-CLAIM-OTHER",
            lines=[{"purchase_order_line_id": other_po_line_id, "quantity": "1",
                    "lot_code": "CLAIM-OTHER-ROLL"}],
        )
        bill_id = create_supplier_bill(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            supplier_invoice_no="INV-CLAIM-OTHER", invoice_date=now,
            purchase_order_id=other_order_id,
            lines=[{"description": "Other order fabric", "quantity": "1",
                    "unit_price_minor": 1000,
                    "purchase_order_line_id": other_po_line_id}],
        )
        post_supplier_bill(bill_id)
        with self.assertRaises(SupplierClaimRuleError):
            create_supplier_claim(
                organization_id=self.org_id, supplier_account_id=self.supplier_id,
                purchase_order_id=self.order_id, supplier_bill_id=bill_id,
                claim_no="CLM-WRONG-BILL", claim_type="price_variance",
                description="Bill does not belong to the claim order.",
            )
        claim_id = create_supplier_claim(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            purchase_order_id=self.order_id, claim_no="CLM-SETTLE-WRONG-PO",
            claim_type="quality_defect", description="Claim tied to the original order.",
            requested_amount_minor=1000,
        )
        transition_supplier_claim(claim_id=claim_id, target_status="submitted")
        transition_supplier_claim(
            claim_id=claim_id, target_status="accepted",
            approved_amount_minor=1000, resolution="Accepted for test.",
        )
        note_id = create_supplier_credit_note(
            organization_id=self.org_id, supplier_account_id=self.supplier_id,
            supplier_bill_id=bill_id, credit_note_no="CN-CLAIM-WRONG-PO",
            issued_at=now, subtotal_minor=1000,
        )
        post_supplier_credit_note(note_id)
        with self.assertRaises(SupplierClaimRuleError):
            settle_supplier_claim(claim_id=claim_id, supplier_credit_note_id=note_id)



if __name__ == "__main__":
    unittest.main()
