import unittest
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import sana_core.db as db_module
from sana_core.models import (
    Base, InventoryLot, InventoryMovement, Organization, Person,
    PurchaseOrder, PurchaseOrderLine, PurchaseReceipt, StockItem,
    StockLocation, SupplierAccount, PurchaseReceiptLine, SupplierReturn,
    LedgerAccount, SupplierAccountingRule, JournalEntry, JournalLine,
)
from sana_core.purchasing import (
    PurchasingRuleError, create_purchase_order, create_supplier_account,
    receive_purchase_order, inspect_purchase_receipt,
    create_supplier_return, post_supplier_return, allocate_purchase_landed_cost,
)


class PurchasingIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.previous_engine, self.previous_factory = db_module._engine, db_module._factory
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
        )
        db_module._engine = self.engine
        db_module._factory = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False)
        Base.metadata.create_all(self.engine)
        with db_module.session_scope() as db:
            org = Organization(code="BUY-TEST", legal_name="Buying Test", display_name="Buying Test")
            person = Person(person_type="company", display_name="Test Mill")
            db.add_all([org, person])
            db.flush()
            item = StockItem(organization_id=org.id, sku="FAB-BUY-1", title="Grey fabric", base_unit="meter")
            location = StockLocation(organization_id=org.id, code="WH-BUY", name="Receiving warehouse")
            db.add_all([item, location])
            db.flush()
            self.organization_id, self.person_id = org.id, person.id
            self.item_id, self.location_id = item.id, location.id

    def tearDown(self):
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()
        db_module._engine, db_module._factory = self.previous_engine, self.previous_factory

    def test_supplier_purchase_and_receipt_quality_hold(self):
        supplier_id = create_supplier_account(
            organization_id=self.organization_id, person_id=self.person_id,
            account_code="SUP-001", payment_terms_days=30, currency="IRR",
        )
        order_id = create_purchase_order(
            organization_id=self.organization_id, supplier_account_id=supplier_id,
            order_no="PO-001",
            lines=[{"stock_item_id": self.item_id, "quantity": "100", "unit_price_minor": 25000}],
        )
        with db_module.session_scope() as db:
            order = db.get(PurchaseOrder, order_id)
            line = db.scalar(select(PurchaseOrderLine).where(PurchaseOrderLine.purchase_order_id == order_id))
            self.assertEqual(order.status, "approved")
            self.assertEqual(order.subtotal_minor, 2500000)
            line_id = line.id
        receipt_id = receive_purchase_order(
            purchase_order_id=order_id, location_id=self.location_id,
            receipt_no="GRN-001",
            lines=[{"purchase_order_line_id": line_id, "quantity": "40", "lot_code": "ROLL-001", "color_code": "GREY"}],
        )
        with db_module.session_scope() as db:
            receipt = db.get(PurchaseReceipt, receipt_id)
            order = db.get(PurchaseOrder, order_id)
            lot = db.scalar(select(InventoryLot).where(InventoryLot.lot_code == "ROLL-001"))
            movement = db.scalar(select(InventoryMovement).where(InventoryMovement.source_id == receipt_id))
            self.assertEqual(receipt.status, "inspection_pending")
            self.assertEqual(order.status, "partially_received")
            self.assertEqual(Decimal(str(lot.quantity_on_hand)), Decimal("40.000"))
            self.assertEqual(lot.quality_status, "inspection_hold")
            self.assertEqual(movement.movement_type, "purchase_receipt")
            line_id = db.scalar(select(PurchaseOrderLine.id).where(PurchaseOrderLine.purchase_order_id == order_id))
        receive_purchase_order(
            purchase_order_id=order_id, location_id=self.location_id,
            receipt_no="GRN-002",
            lines=[{"purchase_order_line_id": line_id, "quantity": "60", "lot_code": "ROLL-002"}],
        )
        with db_module.session_scope() as db:
            self.assertEqual(db.get(PurchaseOrder, order_id).status, "received")

    def test_receipt_quality_inspection_releases_only_accepted_lots(self):
        supplier_id = create_supplier_account(
            organization_id=self.organization_id, person_id=self.person_id,
            account_code="SUP-QA",
        )
        with db_module.session_scope() as db:
            items = [
                StockItem(organization_id=self.organization_id, sku=f"QA-{n}", title=f"QA fabric {n}", base_unit="meter")
                for n in (1, 2)
            ]
            db.add_all(items)
            db.flush()
            stock_ids = [self.item_id, items[0].id, items[1].id]
        order_id = create_purchase_order(
            organization_id=self.organization_id, supplier_account_id=supplier_id,
            order_no="PO-QA-001",
            lines=[{"stock_item_id": sid, "quantity": "10", "unit_price_minor": 100} for sid in stock_ids],
        )
        with db_module.session_scope() as db:
            po_lines = list(db.scalars(select(PurchaseOrderLine).where(PurchaseOrderLine.purchase_order_id == order_id).order_by(PurchaseOrderLine.id)))
            # Resolve by stock item rather than relying on database-generated ordering.
            line_by_stock = {line.stock_item_id: line.id for line in po_lines}
        receipt_id = receive_purchase_order(
            purchase_order_id=order_id, location_id=self.location_id,
            receipt_no="GRN-QA-001",
            lines=[
                {"purchase_order_line_id": line_by_stock[stock_ids[0]], "quantity": "10", "lot_code": "QA-ACCEPT"},
                {"purchase_order_line_id": line_by_stock[stock_ids[1]], "quantity": "10", "lot_code": "QA-HOLD"},
                {"purchase_order_line_id": line_by_stock[stock_ids[2]], "quantity": "10", "lot_code": "QA-REJECT"},
            ],
        )
        with db_module.session_scope() as db:
            receipt_lines = list(db.scalars(select(PurchaseReceiptLine).where(PurchaseReceiptLine.receipt_id == receipt_id)))
            lot_ids = {db.get(InventoryLot, line.inventory_lot_id).lot_code: line.inventory_lot_id for line in receipt_lines}
            line_by_lot = {db.get(InventoryLot, line.inventory_lot_id).lot_code: line.id for line in receipt_lines}
        result = inspect_purchase_receipt(
            receipt_id=receipt_id,
            decisions=[
                {"receipt_line_id": line_by_lot["QA-ACCEPT"], "outcome": "accepted"},
                {"receipt_line_id": line_by_lot["QA-HOLD"], "outcome": "quarantined"},
                {"receipt_line_id": line_by_lot["QA-REJECT"], "outcome": "rejected"},
            ],
            memo="Incoming roll inspection",
        )
        self.assertEqual(result, {"accepted_lines": 1, "quarantined_lines": 1, "rejected_lines": 1})
        with db_module.session_scope() as db:
            self.assertEqual(db.get(PurchaseReceipt, receipt_id).status, "inspection_completed")
            self.assertEqual(db.get(InventoryLot, lot_ids["QA-ACCEPT"]).quality_status, "available")
            self.assertEqual(db.get(InventoryLot, lot_ids["QA-HOLD"]).quality_status, "quarantine")
            self.assertEqual(db.get(InventoryLot, lot_ids["QA-REJECT"]).quality_status, "rejected")

    def test_cumulative_receipt_cannot_exceed_ordered_quantity(self):
        supplier_id = create_supplier_account(
            organization_id=self.organization_id, person_id=self.person_id,
            account_code="SUP-002",
        )
        order_id = create_purchase_order(
            organization_id=self.organization_id, supplier_account_id=supplier_id,
            order_no="PO-002",
            lines=[{"stock_item_id": self.item_id, "quantity": "10", "unit_price_minor": 100}],
        )
        with db_module.session_scope() as db:
            line_id = db.scalar(select(PurchaseOrderLine.id).where(PurchaseOrderLine.purchase_order_id == order_id))
        receive_purchase_order(
            purchase_order_id=order_id, location_id=self.location_id,
            receipt_no="GRN-010",
            lines=[{"purchase_order_line_id": line_id, "quantity": "8", "lot_code": "ROLL-010"}],
        )
        with self.assertRaises(PurchasingRuleError):
            receive_purchase_order(
                purchase_order_id=order_id, location_id=self.location_id,
                receipt_no="GRN-011",
                lines=[{"purchase_order_line_id": line_id, "quantity": "3", "lot_code": "ROLL-011"}],
            )

    def test_supplier_must_belong_to_same_organization(self):
        with db_module.session_scope() as db:
            other = Organization(code="OTHER-BUY", legal_name="Other", display_name="Other")
            db.add(other)
            db.flush()
            other_id = other.id
        with self.assertRaises(PurchasingRuleError):
            create_supplier_account(
                organization_id=other_id, person_id="missing-person",
                account_code="SUP-X",
            )


    def test_quality_inspection_requires_complete_decisions_and_is_atomic(self):
        supplier_id = create_supplier_account(
            organization_id=self.organization_id, person_id=self.person_id,
            account_code="SUP-QA-ATOMIC",
        )
        with db_module.session_scope() as db:
            extra = StockItem(
                organization_id=self.organization_id, sku="QA-ATOMIC-2",
                title="Second fabric", base_unit="meter",
            )
            db.add(extra)
            db.flush()
            stock_ids = [self.item_id, extra.id]
        order_id = create_purchase_order(
            organization_id=self.organization_id, supplier_account_id=supplier_id,
            order_no="PO-QA-ATOMIC",
            lines=[{"stock_item_id": sid, "quantity": "5", "unit_price_minor": 100} for sid in stock_ids],
        )
        with db_module.session_scope() as db:
            order_lines = list(db.scalars(select(PurchaseOrderLine).where(
                PurchaseOrderLine.purchase_order_id == order_id
            )))
            line_by_stock = {line.stock_item_id: line.id for line in order_lines}
        receipt_id = receive_purchase_order(
            purchase_order_id=order_id, location_id=self.location_id,
            receipt_no="GRN-QA-ATOMIC",
            lines=[
                {"purchase_order_line_id": line_by_stock[sid], "quantity": "5",
                 "lot_code": f"QA-ATOMIC-{index}"}
                for index, sid in enumerate(stock_ids, start=1)
            ],
        )
        with db_module.session_scope() as db:
            receipt_lines = list(db.scalars(select(PurchaseReceiptLine).where(
                PurchaseReceiptLine.receipt_id == receipt_id
            )))
            line_ids = [line.id for line in receipt_lines]
            lot_ids = [line.inventory_lot_id for line in receipt_lines]

        with self.assertRaises(PurchasingRuleError):
            inspect_purchase_receipt(
                receipt_id=receipt_id,
                decisions=[{"receipt_line_id": line_ids[0], "outcome": "accepted"}],
            )
        with db_module.session_scope() as db:
            self.assertEqual(db.get(PurchaseReceipt, receipt_id).status, "inspection_pending")
            self.assertTrue(all(
                db.get(InventoryLot, lot_id).quality_status == "inspection_hold"
                for lot_id in lot_ids
            ))

        inspect_purchase_receipt(
            receipt_id=receipt_id,
            decisions=[
                {"receipt_line_id": line_ids[0], "outcome": "accepted"},
                {"receipt_line_id": line_ids[1], "outcome": "quarantined"},
            ],
        )
        with self.assertRaises(PurchasingRuleError):
            inspect_purchase_receipt(
                receipt_id=receipt_id,
                decisions=[
                    {"receipt_line_id": line_ids[0], "outcome": "accepted"},
                    {"receipt_line_id": line_ids[1], "outcome": "quarantined"},
                ],
            )


    def test_supplier_return_posts_traceable_stock_movement_once(self):
        supplier_id = create_supplier_account(
            organization_id=self.organization_id, person_id=self.person_id,
            account_code="SUP-RETURN-01",
        )
        order_id = create_purchase_order(
            organization_id=self.organization_id, supplier_account_id=supplier_id,
            order_no="PO-RETURN-01",
            lines=[{"stock_item_id": self.item_id, "quantity": "20", "unit_price_minor": 500}],
        )
        with db_module.session_scope() as db:
            po_line_id = db.scalar(select(PurchaseOrderLine.id).where(
                PurchaseOrderLine.purchase_order_id == order_id))
        receipt_id = receive_purchase_order(
            purchase_order_id=order_id, location_id=self.location_id,
            receipt_no="GRN-RETURN-01",
            lines=[{"purchase_order_line_id": po_line_id, "quantity": "12", "lot_code": "ROLL-RETURN-01"}],
        )
        with db_module.session_scope() as db:
            receipt_line = db.scalar(select(PurchaseReceiptLine).where(
                PurchaseReceiptLine.receipt_id == receipt_id))
            lot_id, receipt_line_id = receipt_line.inventory_lot_id, receipt_line.id
        with self.assertRaises(PurchasingRuleError):
            create_supplier_return(
                organization_id=self.organization_id, supplier_account_id=supplier_id,
                return_no="SR-RETURN-BEFORE-QA",
                lines=[{"inventory_lot_id": lot_id, "quantity": "1", "reason": "Not inspected"}],
            )
        inspect_purchase_receipt(
            receipt_id=receipt_id,
            decisions=[{"receipt_line_id": receipt_line_id, "outcome": "accepted"}],
        )
        return_id = create_supplier_return(
            organization_id=self.organization_id, supplier_account_id=supplier_id,
            return_no="SR-RETURN-01",
            lines=[{"inventory_lot_id": lot_id, "quantity": "4", "reason": "Fabric defect"}],
        )
        with db_module.session_scope() as db:
            self.assertEqual(db.get(InventoryLot, lot_id).quantity_on_hand, Decimal("12.000"))
        post_supplier_return(return_id)
        with db_module.session_scope() as db:
            self.assertEqual(db.get(InventoryLot, lot_id).quantity_on_hand, Decimal("8.000"))
            movements = list(db.scalars(select(InventoryMovement).where(
                InventoryMovement.source_id == return_id,
                InventoryMovement.movement_type == "supplier_return")))
            self.assertEqual(len(movements), 1)
            self.assertEqual(movements[0].quantity_delta, Decimal("-4.000"))
            self.assertEqual(db.get(SupplierReturn, return_id).status, "posted")
        with self.assertRaises(PurchasingRuleError):
            post_supplier_return(return_id)

    def test_supplier_return_revalidates_stock_before_posting(self):
        supplier_id = create_supplier_account(
            organization_id=self.organization_id, person_id=self.person_id,
            account_code="SUP-RETURN-02",
        )
        order_id = create_purchase_order(
            organization_id=self.organization_id, supplier_account_id=supplier_id,
            order_no="PO-RETURN-02",
            lines=[{"stock_item_id": self.item_id, "quantity": "5", "unit_price_minor": 100}],
        )
        with db_module.session_scope() as db:
            po_line_id = db.scalar(select(PurchaseOrderLine.id).where(
                PurchaseOrderLine.purchase_order_id == order_id))
        receipt_id = receive_purchase_order(
            purchase_order_id=order_id, location_id=self.location_id,
            receipt_no="GRN-RETURN-02",
            lines=[{"purchase_order_line_id": po_line_id, "quantity": "5", "lot_code": "ROLL-RETURN-02"}],
        )
        with db_module.session_scope() as db:
            receipt_line = db.scalar(select(PurchaseReceiptLine).where(
                PurchaseReceiptLine.receipt_id == receipt_id))
            lot_id, receipt_line_id = receipt_line.inventory_lot_id, receipt_line.id
        inspect_purchase_receipt(
            receipt_id=receipt_id,
            decisions=[{"receipt_line_id": receipt_line_id, "outcome": "accepted"}])
        return_id = create_supplier_return(
            organization_id=self.organization_id, supplier_account_id=supplier_id,
            return_no="SR-RETURN-02",
            lines=[{"inventory_lot_id": lot_id, "quantity": "5", "reason": "Incorrect shade"}],
        )
        from sana_core.inventory import reserve_lot
        reserve_lot(
            lot_id=lot_id, organization_id=self.organization_id, quantity="2",
            reserved_for_type="test", reserved_for_id="return-reservation")
        with self.assertRaises(PurchasingRuleError):
            post_supplier_return(return_id)
        with db_module.session_scope() as db:
            self.assertEqual(db.get(InventoryLot, lot_id).quantity_on_hand, Decimal("5.000"))


    def test_landed_cost_is_allocated_by_accepted_quantity_and_capitalized(self):
        supplier_id = create_supplier_account(
            organization_id=self.organization_id, person_id=self.person_id,
            account_code="SUP-LANDED",
        )
        with db_module.session_scope() as db:
            inventory = LedgerAccount(
                organization_id=self.organization_id, code="1300", title="Raw materials",
                account_type="asset", currency="IRR", is_active=True,
            )
            payable = LedgerAccount(
                organization_id=self.organization_id, code="2100", title="Payables",
                account_type="liability", currency="IRR", is_active=True,
            )
            expense = LedgerAccount(
                organization_id=self.organization_id, code="5100", title="Purchases",
                account_type="expense", currency="IRR", is_active=True,
            )
            db.add_all([inventory, payable, expense])
            db.flush()
            inventory_id, payable_id, expense_id = inventory.id, payable.id, expense.id
        from sana_core.payables import configure_supplier_accounting_rule
        configure_supplier_accounting_rule(
            organization_id=self.organization_id,
            accounts_payable_account_id=payable_id,
            purchase_expense_account_id=expense_id,
            raw_material_inventory_account_id=inventory_id,
        )
        order_id = create_purchase_order(
            organization_id=self.organization_id, supplier_account_id=supplier_id,
            order_no="PO-LANDED-01",
            lines=[{"stock_item_id": self.item_id, "quantity": "40", "unit_price_minor": 500}],
        )
        with db_module.session_scope() as db:
            po_line_id = db.scalar(select(PurchaseOrderLine.id).where(
                PurchaseOrderLine.purchase_order_id == order_id))
        receipt_id = receive_purchase_order(
            purchase_order_id=order_id, location_id=self.location_id,
            receipt_no="GRN-LANDED-01",
            lines=[{"purchase_order_line_id": po_line_id, "quantity": "40", "lot_code": "LANDED-ROLL-01"}],
        )
        with db_module.session_scope() as db:
            receipt_line_id = db.scalar(select(PurchaseReceiptLine.id).where(
                PurchaseReceiptLine.receipt_id == receipt_id))
        inspect_purchase_receipt(
            receipt_id=receipt_id,
            decisions=[{"receipt_line_id": receipt_line_id, "outcome": "accepted"}],
        )
        landed_id = allocate_purchase_landed_cost(
            receipt_id=receipt_id, reference="FREIGHT-INV-001",
            amount_minor=4000,
        )
        with db_module.session_scope() as db:
            line = db.get(PurchaseReceiptLine, receipt_line_id)
            self.assertEqual(Decimal(str(line.landed_cost_minor_per_unit)), Decimal("100.000000"))
            landed_entry = db.scalar(select(JournalEntry).where(
                JournalEntry.source_type == "purchase_landed_cost",
                JournalEntry.source_id == receipt_id,
            ))
            self.assertIsNotNone(landed_entry)
            ledger = list(db.scalars(select(JournalLine).where(
                JournalLine.journal_entry_id == landed_entry.id)))
            self.assertEqual(sum(x.debit_minor for x in ledger if x.account_id == inventory_id), 4000)
            self.assertEqual(sum(x.credit_minor for x in ledger if x.account_id == expense_id), 4000)
        with self.assertRaises(PurchasingRuleError):
            allocate_purchase_landed_cost(
                receipt_id=receipt_id, reference="FREIGHT-INV-001",
                amount_minor=4000,
            )
        with db_module.session_scope() as db:
            lot_id = db.scalar(select(InventoryLot.id).where(InventoryLot.lot_code == "LANDED-ROLL-01"))
        return_id = create_supplier_return(
            organization_id=self.organization_id, supplier_account_id=supplier_id,
            return_no="SR-LANDED-01",
            lines=[{"inventory_lot_id": lot_id, "quantity": "5", "reason": "Fabric defect"}],
        )
        post_supplier_return(return_id)
        with db_module.session_scope() as db:
            returned = db.get(__import__("sana_core.models", fromlist=["SupplierReturn"]).SupplierReturn, return_id)
            self.assertIsNotNone(returned.landed_cost_reversal_journal_entry_id)
            reversal_lines = list(db.scalars(select(JournalLine).where(
                JournalLine.journal_entry_id == returned.landed_cost_reversal_journal_entry_id)))
            self.assertEqual(sum(x.debit_minor for x in reversal_lines if x.account_id == expense_id), 500)
            self.assertEqual(sum(x.credit_minor for x in reversal_lines if x.account_id == inventory_id), 500)
            self.assertEqual(db.get(InventoryLot, lot_id).quantity_on_hand, Decimal("35.000"))


if __name__ == "__main__":
    unittest.main()
