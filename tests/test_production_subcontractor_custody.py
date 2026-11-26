import unittest
from decimal import Decimal
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import sana_core.db as db_module
from sana_core.models import (
    Base, Organization, Person, StockItem, StockLocation, InventoryLot,
    InventoryMovement, ProductionSubcontractorDispatch, ProductionSubcontractorReturn,
)
from sana_core.inventory import receive_lot
from sana_core.production import (
    ProductionRuleError, create_production_order, add_production_operation,
    release_production_order, start_production_operation, complete_production_operation,
    dispatch_outsourced_material, receive_outsourced_material,
    get_subcontractor_custody_report, get_production_subcontracting_cost_summary,
    get_production_order_actual_cost_report,
)


class SubcontractorCustodyTests(unittest.TestCase):
    def setUp(self):
        self.old_engine, self.old_factory = db_module._engine, db_module._factory
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        db_module._engine = self.engine
        db_module._factory = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False)
        Base.metadata.create_all(self.engine)
        with db_module.session_scope() as db:
            org = Organization(code="SUB-CUSTODY", legal_name="Subcontractor Custody", display_name="Subcontractor Custody")
            db.add(org)
            db.flush()
            self.org_id = org.id
            self.person = Person(person_type="subcontractor", display_name="Dyeing Partner")
            item = StockItem(organization_id=org.id, sku="GREIGE", title="Greige fabric", base_unit="meter")
            warehouse = StockLocation(organization_id=org.id, code="MAIN", name="Main warehouse")
            subcontractor = StockLocation(organization_id=org.id, code="DYE-EXT", name="Dyeing partner custody", location_type="subcontractor")
            db.add_all([self.person, item, warehouse, subcontractor])
            db.flush()
            self.person_id, self.item_id = self.person.id, item.id
            self.warehouse_id, self.subcontractor_location_id = warehouse.id, subcontractor.id
        self.source_lot_id = receive_lot(
            organization_id=self.org_id, stock_item_id=self.item_id,
            location_id=self.warehouse_id, lot_code="GREIGE-LOT-01", quantity="10",
        )
        self.order_id = create_production_order(
            organization_id=self.org_id, order_no="DYE-ORDER-01",
            output_stock_item_id=self.item_id, planned_quantity="10",
        )
        self.operation_id = add_production_operation(
            production_order_id=self.order_id, sequence_no=1,
            operation_code="DYE", title="Dyeing", processing_type="dyeing",
            processor_person_id=self.person_id, is_outsourced=True,
        )
        release_production_order(production_order_id=self.order_id)
        start_production_operation(operation_id=self.operation_id)

    def tearDown(self):
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()
        db_module._engine, db_module._factory = self.old_engine, self.old_factory

    def test_partial_return_loss_and_full_custody_reconciliation(self):
        dispatch_id = dispatch_outsourced_material(
            operation_id=self.operation_id, source_lot_id=self.source_lot_id,
            subcontractor_location_id=self.subcontractor_location_id,
            dispatch_no="DYE-SEND-001", quantity="6",
            service_charge_minor=125000, currency="IRR",
        )
        report = get_subcontractor_custody_report(organization_id=self.org_id)
        self.assertEqual(report[0]["remaining_quantity"], "6.000")
        self.assertEqual(report[0]["service_charge_minor"], 125000)
        first_return_lot = receive_outsourced_material(
            dispatch_id=dispatch_id, return_location_id=self.warehouse_id,
            returned_quantity="3", loss_quantity="1", return_lot_code="DYE-RET-001",
        )
        with self.assertRaises(ProductionRuleError):
            complete_production_operation(
                operation_id=self.operation_id, input_quantity="6", output_quantity="5",
                waste_quantity="1", output_location_id=self.warehouse_id,
                output_lot_code="FIN-001",
            )
        with self.assertRaises(ProductionRuleError):
            receive_outsourced_material(
                dispatch_id=dispatch_id, return_location_id=self.warehouse_id,
                returned_quantity="3", loss_quantity="0", return_lot_code="DYE-RET-OVER",
            )
        final_return_lot = receive_outsourced_material(
            dispatch_id=dispatch_id, return_location_id=self.warehouse_id,
            returned_quantity="2", loss_quantity="0", return_lot_code="DYE-RET-002",
        )
        with db_module.session_scope() as db:
            dispatch = db.get(ProductionSubcontractorDispatch, dispatch_id)
            self.assertEqual(dispatch.status, "reconciled")
            self.assertEqual(dispatch.returned_quantity, Decimal("5.000"))
            self.assertEqual(dispatch.loss_quantity, Decimal("1.000"))
            custody = db.get(InventoryLot, dispatch.custody_lot_id)
            self.assertEqual(custody.quantity_on_hand, Decimal("0.000"))
            self.assertEqual(db.get(InventoryLot, self.source_lot_id).quantity_on_hand, Decimal("4.000"))
            for lot_id in (first_return_lot, final_return_lot):
                returned = db.get(InventoryLot, lot_id)
                self.assertEqual(returned.quality_status, "work_in_progress")
                self.assertEqual(returned.location_id, self.warehouse_id)
            returns = list(db.scalars(select(ProductionSubcontractorReturn).where(
                ProductionSubcontractorReturn.dispatch_id == dispatch_id
            )))
            self.assertEqual(len(returns), 2)
            movements = list(db.scalars(select(InventoryMovement).where(
                InventoryMovement.source_id == dispatch_id,
                InventoryMovement.source_type == "production_subcontractor_dispatch",
            )))
            self.assertEqual(len(movements), 6)
        self.assertEqual(get_subcontractor_custody_report(organization_id=self.org_id), [])
        cost_rows = get_production_subcontracting_cost_summary(
            organization_id=self.org_id, production_order_id=self.order_id,
        )
        self.assertEqual(len(cost_rows), 1)
        self.assertEqual(cost_rows[0]["service_charge_minor"], 125000)
        self.assertEqual(cost_rows[0]["currency"], "IRR")
        self.assertEqual(cost_rows[0]["service_charge_minor_per_returned_unit"], "25000.000")
        self.assertEqual(cost_rows[0]["accounting_status"], "not_invoiced")

        actual_cost = get_production_order_actual_cost_report(
            organization_id=self.org_id, production_order_id=self.order_id,
        )
        self.assertEqual(actual_cost["order_no"], "DYE-ORDER-01")
        self.assertEqual(actual_cost["currency_summaries"][0]["currency"], "IRR")
        self.assertEqual(actual_cost["currency_summaries"][0]["dispatch_estimate_minor"], 125000)
        self.assertEqual(actual_cost["currency_summaries"][0]["posted_subcontractor_cost_minor"], 0)
        self.assertEqual(actual_cost["accounting_posting_status"], "report_only_wip_transfer_not_yet_posted")

    def test_cumulative_dispatch_cannot_exceed_operation_input(self):
        dispatch_outsourced_material(
            operation_id=self.operation_id, source_lot_id=self.source_lot_id,
            subcontractor_location_id=self.subcontractor_location_id,
            dispatch_no="DYE-SEND-LIMIT-01", quantity="6",
        )
        with self.assertRaises(ProductionRuleError):
            dispatch_outsourced_material(
                operation_id=self.operation_id, source_lot_id=self.source_lot_id,
                subcontractor_location_id=self.subcontractor_location_id,
                dispatch_no="DYE-SEND-LIMIT-02", quantity="5",
            )

    def test_dispatch_requires_active_outsourced_operation_and_subcontractor_location(self):
        with self.assertRaises(ProductionRuleError):
            dispatch_outsourced_material(
                operation_id=self.operation_id, source_lot_id=self.source_lot_id,
                subcontractor_location_id=self.warehouse_id,
                dispatch_no="BAD-LOC", quantity="2",
            )


if __name__ == "__main__":
    unittest.main()
