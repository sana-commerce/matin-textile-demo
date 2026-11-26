import unittest
from decimal import Decimal
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import sana_core.db as db_module
from sana_core.models import (
    Base, Organization, StockItem, StockLocation, InventoryLot,
    InventoryCount, InventoryCountLine, InventoryMovement,
)
from sana_core.inventory import (
    InventoryRuleError, receive_lot, reserve_lot, fulfill_reservation,
    create_inventory_count, record_inventory_count, submit_inventory_count,
    post_inventory_count, cancel_inventory_count,
)


class InventoryCountIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.old_engine, self.old_factory = db_module._engine, db_module._factory
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        db_module._engine = self.engine
        db_module._factory = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False)
        Base.metadata.create_all(self.engine)
        with db_module.session_scope() as db:
            org = Organization(code="COUNT-TEST", legal_name="Count Test", display_name="Count Test")
            db.add(org)
            db.flush()
            self.org_id = org.id
            stock = StockItem(organization_id=org.id, sku="COUNT-FABRIC", title="Count fabric", base_unit="meter")
            location = StockLocation(organization_id=org.id, code="COUNT-WH", name="Count warehouse")
            db.add_all([stock, location])
            db.flush()
            self.stock_id, self.location_id = stock.id, location.id
        self.lot_a = receive_lot(
            organization_id=self.org_id, stock_item_id=self.stock_id,
            location_id=self.location_id, lot_code="COUNT-ROLL-A", quantity="10",
        )
        self.lot_b = receive_lot(
            organization_id=self.org_id, stock_item_id=self.stock_id,
            location_id=self.location_id, lot_code="COUNT-ROLL-B", quantity="5",
        )

    def tearDown(self):
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()
        db_module._engine, db_module._factory = self.old_engine, self.old_factory

    def test_count_posts_positive_and_negative_variances_as_ledger_movements(self):
        count_id = create_inventory_count(
            organization_id=self.org_id, location_id=self.location_id,
            count_no="CNT-001",
        )
        with db_module.session_scope() as db:
            lines = list(db.scalars(select(InventoryCountLine).where(
                InventoryCountLine.count_id == count_id)))
            line_ids = {line.lot_id: line.id for line in lines}
        record_inventory_count(
            count_id=count_id, organization_id=self.org_id, lot_id=self.lot_a,
            counted_quantity="9", notes="One meter shortage",
        )
        record_inventory_count(
            count_id=count_id, organization_id=self.org_id, lot_id=self.lot_b,
            counted_quantity="7", notes="Two meters surplus",
        )
        submit_inventory_count(count_id=count_id, organization_id=self.org_id)
        result = post_inventory_count(count_id=count_id, organization_id=self.org_id)
        self.assertEqual(result["status"], "posted")
        self.assertEqual(result["positive_adjustment"], "2.000")
        self.assertEqual(result["negative_adjustment"], "1.000")
        with db_module.session_scope() as db:
            self.assertEqual(db.get(InventoryLot, self.lot_a).quantity_on_hand, Decimal("9.000"))
            self.assertEqual(db.get(InventoryLot, self.lot_b).quantity_on_hand, Decimal("7.000"))
            count = db.get(InventoryCount, count_id)
            self.assertEqual(count.status, "posted")
            self.assertEqual(len(list(db.scalars(select(InventoryMovement).where(
                InventoryMovement.source_type == "inventory_count",
                InventoryMovement.source_id == count_id)))), 2)
        with self.assertRaises(InventoryRuleError):
            post_inventory_count(count_id=count_id, organization_id=self.org_id)

    def test_count_cannot_post_if_stock_moved_after_snapshot(self):
        count_id = create_inventory_count(
            organization_id=self.org_id, location_id=self.location_id,
            count_no="CNT-STALE", lot_ids=[self.lot_a],
        )
        record_inventory_count(
            count_id=count_id, organization_id=self.org_id, lot_id=self.lot_a,
            counted_quantity="10",
        )
        submit_inventory_count(count_id=count_id, organization_id=self.org_id)
        reservation_id = reserve_lot(
            lot_id=self.lot_a, organization_id=self.org_id, quantity="1",
            reserved_for_type="test", reserved_for_id="post-count-issue",
        )
        fulfill_reservation(reservation_id=reservation_id, organization_id=self.org_id)
        with self.assertRaises(InventoryRuleError):
            post_inventory_count(count_id=count_id, organization_id=self.org_id)
        with db_module.session_scope() as db:
            self.assertEqual(db.get(InventoryCount, count_id).status, "submitted")
            self.assertEqual(db.get(InventoryLot, self.lot_a).quantity_on_hand, Decimal("9.000"))


    def test_full_location_count_detects_new_stock_received_after_snapshot(self):
        count_id = create_inventory_count(
            organization_id=self.org_id, location_id=self.location_id,
            count_no="CNT-NEW-LOT",
        )
        record_inventory_count(
            count_id=count_id, organization_id=self.org_id, lot_id=self.lot_a,
            counted_quantity="10",
        )
        record_inventory_count(
            count_id=count_id, organization_id=self.org_id, lot_id=self.lot_b,
            counted_quantity="5",
        )
        receive_lot(
            organization_id=self.org_id, stock_item_id=self.stock_id,
            location_id=self.location_id, lot_code="COUNT-ROLL-NEW",
            quantity="2",
        )
        submit_inventory_count(count_id=count_id, organization_id=self.org_id)
        with self.assertRaises(InventoryRuleError):
            post_inventory_count(count_id=count_id, organization_id=self.org_id)
        with db_module.session_scope() as db:
            self.assertEqual(db.get(InventoryCount, count_id).status, "submitted")

    def test_count_cannot_reduce_stock_below_active_reservations(self):
        count_id = create_inventory_count(
            organization_id=self.org_id, location_id=self.location_id,
            count_no="CNT-RESERVED", lot_ids=[self.lot_a],
        )
        reserve_lot(
            lot_id=self.lot_a, organization_id=self.org_id, quantity="2",
            reserved_for_type="test", reserved_for_id="active-commitment",
        )
        record_inventory_count(
            count_id=count_id, organization_id=self.org_id, lot_id=self.lot_a,
            counted_quantity="1",
        )
        submit_inventory_count(count_id=count_id, organization_id=self.org_id)
        with self.assertRaises(InventoryRuleError):
            post_inventory_count(count_id=count_id, organization_id=self.org_id)

    def test_every_lot_must_be_counted_and_unposted_count_can_be_cancelled(self):
        count_id = create_inventory_count(
            organization_id=self.org_id, location_id=self.location_id,
            count_no="CNT-CANCEL",
        )
        with self.assertRaises(InventoryRuleError):
            submit_inventory_count(count_id=count_id, organization_id=self.org_id)
        cancel_inventory_count(count_id=count_id, organization_id=self.org_id)
        with db_module.session_scope() as db:
            self.assertEqual(db.get(InventoryCount, count_id).status, "cancelled")
            self.assertEqual(db.get(InventoryLot, self.lot_a).quantity_on_hand, Decimal("10.000"))


if __name__ == "__main__":
    unittest.main()
