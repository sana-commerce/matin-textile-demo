import unittest
from decimal import Decimal
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import sana_core.db as db_module
from sana_core.models import (
    Base, Organization, StockItem, StockLocation, InventoryLot,
    InventoryReservation, InventoryMovement, ProductionMaterialRequirement,
    ProductionOutputReceipt, AuditEvent,
)
from sana_core.inventory import receive_lot
from sana_core.production import (
    ProductionRuleError, create_production_order, add_production_operation,
    add_material_requirement, release_production_order,
    reserve_production_materials, issue_production_materials,
    start_production_operation, complete_production_operation,
    inspect_production_output_receipt,
)


class ProductionInventoryIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.old_engine, self.old_factory = db_module._engine, db_module._factory
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        db_module._engine = self.engine
        db_module._factory = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False)
        Base.metadata.create_all(self.engine)
        with db_module.session_scope() as db:
            org = Organization(code="PROD-STOCK", legal_name="Production Stock", display_name="Production Stock")
            db.add(org)
            db.flush()
            self.org_id = org.id
            raw = StockItem(organization_id=org.id, sku="RAW-FABRIC", title="Raw fabric", base_unit="meter")
            output = StockItem(organization_id=org.id, sku="FIN-FABRIC", title="Finished fabric", base_unit="meter")
            location = StockLocation(organization_id=org.id, code="PROD-WH", name="Production warehouse")
            db.add_all([raw, output, location])
            db.flush()
            self.raw_id, self.output_id, self.location_id = raw.id, output.id, location.id
        self.lot_a = receive_lot(
            organization_id=self.org_id, stock_item_id=self.raw_id,
            location_id=self.location_id, lot_code="RAW-LOT-A", quantity="4",
        )
        self.lot_b = receive_lot(
            organization_id=self.org_id, stock_item_id=self.raw_id,
            location_id=self.location_id, lot_code="RAW-LOT-B", quantity="6",
        )

    def tearDown(self):
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()
        db_module._engine, db_module._factory = self.old_engine, self.old_factory

    def _make_order(self, order_no, required_quantity="7"):
        order_id = create_production_order(
            organization_id=self.org_id, order_no=order_no,
            output_stock_item_id=self.output_id, planned_quantity="5",
        )
        operation_id = add_production_operation(
            production_order_id=order_id, sequence_no=1,
            operation_code="CUT", title="Cutting", processing_type="cutting",
        )
        requirement_id = add_material_requirement(
            production_order_id=order_id, stock_item_id=self.raw_id,
            required_quantity=required_quantity, base_unit="meter",
        )
        release_production_order(production_order_id=order_id)
        return order_id, operation_id, requirement_id

    def test_materials_are_reserved_fifo_issued_once_and_gate_first_operation(self):
        order_id, operation_id, requirement_id = self._make_order("PROD-001")
        with self.assertRaises(ProductionRuleError):
            start_production_operation(operation_id=operation_id)
        reserved = reserve_production_materials(production_order_id=order_id)
        self.assertEqual(reserved["reserved_by_requirement"][requirement_id], "7.000")
        with db_module.session_scope() as db:
            lot_a = db.get(InventoryLot, self.lot_a)
            lot_b = db.get(InventoryLot, self.lot_b)
            self.assertEqual(lot_a.quantity_reserved, Decimal("4.000"))
            self.assertEqual(lot_b.quantity_reserved, Decimal("3.000"))
        issued = issue_production_materials(production_order_id=order_id)
        self.assertEqual(issued[requirement_id], "7.000")
        self.assertEqual(issue_production_materials(production_order_id=order_id), {})
        start_production_operation(operation_id=operation_id)
        receipt_id = complete_production_operation(
            operation_id=operation_id, input_quantity="5",
            output_quantity="4", waste_quantity="1",
            output_location_id=self.location_id, output_lot_code="FIN-LOT-001",
        )
        with db_module.session_scope() as db:
            requirement = db.get(ProductionMaterialRequirement, requirement_id)
            self.assertEqual(requirement.issued_quantity, Decimal("7.000"))
            self.assertEqual(db.get(InventoryLot, self.lot_a).quantity_on_hand, Decimal("0.000"))
            self.assertEqual(db.get(InventoryLot, self.lot_b).quantity_on_hand, Decimal("3.000"))
            self.assertEqual(db.get(InventoryLot, self.lot_a).quantity_reserved, Decimal("0.000"))
            output_receipt = db.get(ProductionOutputReceipt, receipt_id)
            output_lot = db.get(InventoryLot, output_receipt.inventory_lot_id)
            self.assertEqual(output_lot.quantity_on_hand, Decimal("4.000"))
            self.assertEqual(output_lot.quality_status, "pending_inspection")
            issues = list(db.scalars(select(InventoryMovement).where(
                InventoryMovement.source_type == "production_material_requirement",
                InventoryMovement.source_id == requirement_id,
            )))
            self.assertEqual(len(issues), 2)
            self.assertEqual(sum((Decimal(row.quantity_delta) for row in issues), Decimal("0")),
                             Decimal("-7.000"))

    def test_final_production_output_quality_inspection_releases_or_blocks_lot(self):
        for index, outcome in enumerate(("accepted", "quarantined", "rejected"), start=1):
            order_id = create_production_order(
                organization_id=self.org_id, order_no=f"PROD-QA-{index}",
                output_stock_item_id=self.output_id, planned_quantity="5",
            )
            operation_id = add_production_operation(
                production_order_id=order_id, sequence_no=1,
                operation_code="FINISH", title="Finishing", processing_type="finishing",
            )
            release_production_order(production_order_id=order_id)
            start_production_operation(operation_id=operation_id)
            receipt_id = complete_production_operation(
                operation_id=operation_id, input_quantity="5",
                output_quantity="4.8", waste_quantity="0.2",
                output_location_id=self.location_id,
                output_lot_code=f"FIN-QA-{index}",
            )
            result = inspect_production_output_receipt(
                receipt_id=receipt_id, outcome=outcome, memo=f"QA result {outcome}",
            )
            expected_lot_status = {
                "accepted": "available",
                "quarantined": "quarantine",
                "rejected": "rejected",
            }[outcome]
            self.assertEqual(result["outcome"], outcome)
            self.assertEqual(result["inventory_quality_status"], expected_lot_status)
            with db_module.session_scope() as db:
                receipt = db.get(ProductionOutputReceipt, receipt_id)
                lot = db.get(InventoryLot, receipt.inventory_lot_id)
                self.assertEqual(receipt.quality_status, outcome)
                self.assertIsNotNone(receipt.inspected_at)
                self.assertEqual(receipt.inspection_memo, f"QA result {outcome}")
                self.assertEqual(lot.quality_status, expected_lot_status)
                audit = db.scalar(select(AuditEvent).where(
                    AuditEvent.event_code == f"production.quality.{outcome}",
                    AuditEvent.entity_id == lot.id,
                ))
                self.assertIsNotNone(audit)
            with self.assertRaises(ProductionRuleError):
                inspect_production_output_receipt(
                    receipt_id=receipt_id, outcome="accepted",
                )

    def test_intermediate_wip_receipt_cannot_be_released_as_finished_goods(self):
        order_id = create_production_order(
            organization_id=self.org_id, order_no="PROD-QA-WIP",
            output_stock_item_id=self.output_id, planned_quantity="5",
        )
        add_production_operation(
            production_order_id=order_id, sequence_no=1,
            operation_code="WEAVE", title="Weaving", processing_type="weaving",
        )
        add_production_operation(
            production_order_id=order_id, sequence_no=2,
            operation_code="DYE", title="Dyeing", processing_type="dyeing",
        )
        release_production_order(production_order_id=order_id)
        with db_module.session_scope() as db:
            first = db.scalar(select(__import__("sana_core.models", fromlist=["ProductionOperation"]).ProductionOperation).where(
                __import__("sana_core.models", fromlist=["ProductionOperation"]).ProductionOperation.production_order_id == order_id,
                __import__("sana_core.models", fromlist=["ProductionOperation"]).ProductionOperation.sequence_no == 1,
            ))
            first_id = first.id
        start_production_operation(operation_id=first_id)
        receipt_id = complete_production_operation(
            operation_id=first_id, input_quantity="5",
            output_quantity="4.5", waste_quantity="0.5",
            output_location_id=self.location_id, output_lot_code="WIP-QA-001",
        )
        with self.assertRaises(ProductionRuleError):
            inspect_production_output_receipt(receipt_id=receipt_id, outcome="accepted")

    def test_intermediate_operation_creates_traceable_wip_and_next_stage_consumes_exact_lot(self):
        order_id = create_production_order(
            organization_id=self.org_id, order_no="PROD-WIP-CHAIN",
            output_stock_item_id=self.output_id, planned_quantity="5",
        )
        first = add_production_operation(
            production_order_id=order_id, sequence_no=1,
            operation_code="WEAVE", title="Weaving", processing_type="weaving",
        )
        second = add_production_operation(
            production_order_id=order_id, sequence_no=2,
            operation_code="DYE", title="Dyeing", processing_type="dyeing",
        )
        release_production_order(production_order_id=order_id)
        start_production_operation(operation_id=first)
        first_receipt_id = complete_production_operation(
            operation_id=first, input_quantity="5", output_quantity="4.5",
            waste_quantity="0.5", output_location_id=self.location_id,
            output_lot_code="WIP-WEAVE-001",
        )
        with db_module.session_scope() as db:
            first_receipt = db.get(ProductionOutputReceipt, first_receipt_id)
            wip_lot_id = first_receipt.inventory_lot_id
            wip_lot = db.get(InventoryLot, wip_lot_id)
            self.assertEqual(wip_lot.quality_status, "work_in_progress")
            self.assertEqual(wip_lot.quantity_on_hand, Decimal("4.500"))
        start_production_operation(operation_id=second)
        with self.assertRaises(ProductionRuleError):
            complete_production_operation(
                operation_id=second, input_quantity="4",
                output_quantity="3.8", waste_quantity="0.2",
                output_location_id=self.location_id, output_lot_code="FIN-WRONG",
            )
        final_receipt_id = complete_production_operation(
            operation_id=second, input_quantity="4",
            output_quantity="3.8", waste_quantity="0.2",
            input_lot_id=wip_lot_id, output_location_id=self.location_id,
            output_lot_code="FIN-WIP-CHAIN",
        )
        with db_module.session_scope() as db:
            source_wip = db.get(InventoryLot, wip_lot_id)
            self.assertEqual(source_wip.quantity_on_hand, Decimal("0.500"))
            final_receipt = db.get(ProductionOutputReceipt, final_receipt_id)
            final_lot = db.get(InventoryLot, final_receipt.inventory_lot_id)
            self.assertEqual(final_lot.quality_status, "pending_inspection")
            self.assertEqual(final_lot.quantity_on_hand, Decimal("3.800"))
            issue = db.scalar(select(InventoryMovement).where(
                InventoryMovement.source_type == "production_operation",
                InventoryMovement.source_id == second,
                InventoryMovement.movement_type == "production_wip_issue",
            ))
            self.assertEqual(issue.quantity_delta, Decimal("-4.000"))

    def test_insufficient_stock_does_not_partially_reserve_materials(self):
        order_id, _, requirement_id = self._make_order("PROD-002", required_quantity="12")
        with self.assertRaises(ProductionRuleError):
            reserve_production_materials(production_order_id=order_id)
        with db_module.session_scope() as db:
            self.assertEqual(db.get(InventoryLot, self.lot_a).quantity_reserved, Decimal("0.000"))
            self.assertEqual(db.get(InventoryLot, self.lot_b).quantity_reserved, Decimal("0.000"))
            self.assertEqual(db.get(ProductionMaterialRequirement, requirement_id).issued_quantity,
                             Decimal("0.000"))


if __name__ == "__main__":
    unittest.main()
