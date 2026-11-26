import unittest
from decimal import Decimal
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import sana_core.db as db_module
from sana_core.models import (
    Base, Organization, StockItem, StockLocation, InventoryLot,
    InventoryMovement, InventoryTransfer, InventoryTransferLine,
    InventoryTransferReceiptLine,
)
from sana_core.inventory import (
    InventoryRuleError, receive_lot, reserve_lot, create_inventory_transfer,
    dispatch_inventory_transfer, receive_inventory_transfer, cancel_inventory_transfer,
    get_inventory_balance_report,
)


class InventoryTransferIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.old_engine, self.old_factory = db_module._engine, db_module._factory
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        db_module._engine = self.engine
        db_module._factory = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False)
        Base.metadata.create_all(self.engine)
        with db_module.session_scope() as db:
            org = Organization(code="XFER-TEST", legal_name="Transfer Test", display_name="Transfer Test")
            db.add(org)
            db.flush()
            self.org_id = org.id
            stock = StockItem(organization_id=org.id, sku="XFER-FABRIC", title="Transfer fabric", base_unit="meter")
            source = StockLocation(organization_id=org.id, code="XFER-A", name="Warehouse A")
            destination = StockLocation(organization_id=org.id, code="XFER-B", name="Warehouse B")
            db.add_all([stock, source, destination])
            db.flush()
            self.stock_id, self.source_id, self.destination_id = stock.id, source.id, destination.id
        self.lot_id = receive_lot(
            organization_id=self.org_id, stock_item_id=self.stock_id,
            location_id=self.source_id, lot_code="ROLL-XFER-001", quantity="10",
            color_code="NAVY",
        )

    def tearDown(self):
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()
        db_module._engine, db_module._factory = self.old_engine, self.old_factory

    def test_transfer_supports_in_transit_and_partial_receipt_without_losing_traceability(self):
        reservation_id = reserve_lot(
            lot_id=self.lot_id, organization_id=self.org_id, quantity="2",
            reserved_for_type="test", reserved_for_id="keep-at-source",
        )
        transfer_id = create_inventory_transfer(
            organization_id=self.org_id, transfer_no="TR-001",
            source_location_id=self.source_id, destination_location_id=self.destination_id,
            lines=[{"lot_id": self.lot_id, "quantity": "8"}],
        )
        with db_module.session_scope() as db:
            transfer_line_id = db.scalar(select(InventoryTransferLine.id).where(
                InventoryTransferLine.transfer_id == transfer_id))
        dispatch_inventory_transfer(transfer_id=transfer_id, organization_id=self.org_id)
        in_transit_report = get_inventory_balance_report(self.org_id)
        self.assertEqual(in_transit_report["totals"]["in_transit"], "8.000")
        self.assertEqual(in_transit_report["totals"]["available"], "0")
        with db_module.session_scope() as db:
            source = db.get(InventoryLot, self.lot_id)
            transfer = db.get(InventoryTransfer, transfer_id)
            self.assertEqual(source.quantity_on_hand, Decimal("2"))
            self.assertEqual(transfer.status, "dispatched")
            self.assertEqual(list(db.scalars(select(InventoryLot).where(
                InventoryLot.location_id == self.destination_id))), [])
        first = receive_inventory_transfer(
            transfer_id=transfer_id, organization_id=self.org_id,
            lines=[{"transfer_line_id": transfer_line_id, "quantity": "3"}],
        )
        self.assertEqual(first["status"], "partially_received")
        second = receive_inventory_transfer(
            transfer_id=transfer_id, organization_id=self.org_id,
            lines=[{"transfer_line_id": transfer_line_id, "quantity": "5"}],
        )
        self.assertEqual(second["status"], "received")
        final_report = get_inventory_balance_report(self.org_id)
        self.assertEqual(final_report["totals"]["in_transit"], "0")
        self.assertEqual(final_report["totals"]["available"], "8.000")
        with db_module.session_scope() as db:
            transfer = db.get(InventoryTransfer, transfer_id)
            line = db.get(InventoryTransferLine, transfer_line_id)
            destination_lots = list(db.scalars(select(InventoryLot).where(
                InventoryLot.location_id == self.destination_id)))
            receipts = list(db.scalars(select(InventoryTransferReceiptLine).where(
                InventoryTransferReceiptLine.transfer_line_id == transfer_line_id)))
            movements = list(db.scalars(select(InventoryMovement).where(
                InventoryMovement.source_id == transfer_id)))
            self.assertEqual(transfer.status, "received")
            self.assertEqual(line.received_quantity, Decimal("8"))
            self.assertEqual(sorted([lot.quantity_on_hand for lot in destination_lots]),
                             [Decimal("3.000"), Decimal("5.000")])
            self.assertEqual(len(receipts), 2)
            self.assertEqual(sum((Decimal(m.quantity_delta) for m in movements), Decimal("0")), Decimal("0"))
            self.assertTrue(all(lot.color_code == "NAVY" for lot in destination_lots))
        with self.assertRaises(InventoryRuleError):
            receive_inventory_transfer(
                transfer_id=transfer_id, organization_id=self.org_id,
                lines=[{"transfer_line_id": transfer_line_id, "quantity": "1"}],
            )
        self.assertIsNotNone(reservation_id)

    def test_transfer_cannot_move_reserved_stock_and_draft_cancel_is_stock_neutral(self):
        reserve_lot(
            lot_id=self.lot_id, organization_id=self.org_id, quantity="3",
            reserved_for_type="test", reserved_for_id="reserved-stock",
        )
        with self.assertRaises(InventoryRuleError):
            create_inventory_transfer(
                organization_id=self.org_id, transfer_no="TR-OVER",
                source_location_id=self.source_id, destination_location_id=self.destination_id,
                lines=[{"lot_id": self.lot_id, "quantity": "8"}],
            )
        transfer_id = create_inventory_transfer(
            organization_id=self.org_id, transfer_no="TR-CANCEL",
            source_location_id=self.source_id, destination_location_id=self.destination_id,
            lines=[{"lot_id": self.lot_id, "quantity": "5"}],
        )
        cancel_inventory_transfer(transfer_id=transfer_id, organization_id=self.org_id)
        with db_module.session_scope() as db:
            lot = db.get(InventoryLot, self.lot_id)
            transfer = db.get(InventoryTransfer, transfer_id)
            self.assertEqual(lot.quantity_on_hand, Decimal("10"))
            self.assertEqual(lot.quantity_reserved, Decimal("3"))
            self.assertEqual(transfer.status, "cancelled")

    def test_dispatch_revalidates_stock_after_transfer_draft_was_created(self):
        transfer_id = create_inventory_transfer(
            organization_id=self.org_id, transfer_no="TR-STALE",
            source_location_id=self.source_id, destination_location_id=self.destination_id,
            lines=[{"lot_id": self.lot_id, "quantity": "8"}],
        )
        reserve_lot(
            lot_id=self.lot_id, organization_id=self.org_id, quantity="3",
            reserved_for_type="test", reserved_for_id="late-reservation",
        )
        with self.assertRaises(InventoryRuleError):
            dispatch_inventory_transfer(transfer_id=transfer_id, organization_id=self.org_id)
        with db_module.session_scope() as db:
            self.assertEqual(db.get(InventoryLot, self.lot_id).quantity_on_hand, Decimal("10"))
            self.assertEqual(db.get(InventoryTransfer, transfer_id).status, "draft")


if __name__ == "__main__":
    unittest.main()
