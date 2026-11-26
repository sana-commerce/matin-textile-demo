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
    StockLocation, SupplierAccount,
)
from sana_core.purchasing import (
    PurchasingRuleError, create_purchase_order, create_supplier_account,
    receive_purchase_order,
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


if __name__ == "__main__":
    unittest.main()
