import unittest
from decimal import Decimal
from datetime import datetime, timezone
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import sana_core.db as db_module
from sana_core.models import (
    Base, Organization, StockItem, StockLocation, InventoryLot, LedgerAccount,
    InventoryReservation, InventoryMovement, ProductionMaterialRequirement,
    ProductionOutputReceipt, ProductionWasteDisposition, AuditEvent, ProductionOperation, Person, LedgerAccount,
    PurchaseOrderLine, JournalEntry, JournalLine,
)
from sana_core.inventory import receive_lot
from sana_core.purchasing import create_supplier_account, create_purchase_order, receive_purchase_order, inspect_purchase_receipt
from sana_core.payables import configure_supplier_accounting_rule, create_supplier_bill, post_supplier_bill
from sana_core.production import (
    ProductionRuleError, create_production_order, add_production_operation,
    add_material_requirement, release_production_order,
    reserve_production_materials, issue_production_materials,
    start_production_operation, complete_production_operation,
    inspect_production_output_receipt, record_production_waste_disposition,
    inspect_recovered_scrap_lot, get_production_order_actual_cost_report,
    post_production_waste_accounting,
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

    def test_waste_is_classified_and_recoverable_scrap_enters_quarantine(self):
        order_id, operation_id, _ = self._make_order("PROD-WASTE-001")
        reserve_production_materials(production_order_id=order_id)
        issue_production_materials(production_order_id=order_id)
        start_production_operation(operation_id=operation_id)
        complete_production_operation(
            operation_id=operation_id, input_quantity="5",
            output_quantity="4.5", waste_quantity="0.5",
            output_location_id=self.location_id, output_lot_code="FIN-WASTE-001",
        )
        with db_module.session_scope() as db:
            scrap_item = StockItem(
                organization_id=self.org_id, sku="SCRAP-FABRIC",
                title="Recoverable fabric scrap", base_unit="meter",
                item_type="raw_material",
            )
            db.add(scrap_item)
            db.flush()
            scrap_item_id = scrap_item.id
        recovered = record_production_waste_disposition(
            operation_id=operation_id, reference="WASTE-REC-001",
            disposition="recoverable", quantity="0.2",
            recovered_stock_item_id=scrap_item_id,
            recovery_location_id=self.location_id, reason="Reusable clean offcuts",
        )
        lost = record_production_waste_disposition(
            operation_id=operation_id, reference="WASTE-LOSS-001",
            disposition="nonrecoverable", quantity="0.3",
            reason="Contaminated trimming",
        )
        with db_module.session_scope() as db:
            lot = db.get(InventoryLot, recovered["recovered_lot_id"])
            self.assertEqual(lot.quantity_on_hand, Decimal("0.200"))
            self.assertEqual(lot.quality_status, "pending_inspection")
            movement = db.scalar(select(InventoryMovement).where(
                InventoryMovement.source_type == "production_waste_disposition",
                InventoryMovement.source_id == "WASTE-REC-001",
            ))
            self.assertEqual(movement.quantity_delta, Decimal("0.200"))
        result = inspect_recovered_scrap_lot(
            lot_id=recovered["recovered_lot_id"], outcome="accepted",
            memo="Approved for reuse",
        )
        self.assertEqual(result["inventory_quality_status"], "available")
        with db_module.session_scope() as db:
            ap = LedgerAccount(organization_id=self.org_id, code="2100", title="Payables", account_type="liability", currency="IRR")
            purchase_expense = LedgerAccount(organization_id=self.org_id, code="5100", title="Purchases", account_type="expense", currency="IRR")
            wip = LedgerAccount(organization_id=self.org_id, code="1305", title="Production WIP", account_type="asset", currency="IRR")
            scrap_asset = LedgerAccount(organization_id=self.org_id, code="1310", title="Recoverable scrap", account_type="asset", currency="IRR")
            waste_expense = LedgerAccount(organization_id=self.org_id, code="5205", title="Production waste", account_type="expense", currency="IRR")
            db.add_all([ap, purchase_expense, wip, scrap_asset, waste_expense])
            db.flush()
            account_ids = (ap.id, purchase_expense.id, wip.id, scrap_asset.id, waste_expense.id)
        from sana_core.payables import configure_supplier_accounting_rule
        configure_supplier_accounting_rule(
            organization_id=self.org_id, accounts_payable_account_id=account_ids[0],
            purchase_expense_account_id=account_ids[1],
            production_wip_account_id=account_ids[2],
            production_waste_expense_account_id=account_ids[4],
            recoverable_waste_inventory_account_id=account_ids[3],
        )
        posted = post_production_waste_accounting(
            disposition_id=recovered["disposition_id"], amount_minor=1250, currency="IRR",
        )
        self.assertEqual(posted["amount_minor"], 1250)
        with db_module.session_scope() as db:
            journal = db.get(JournalEntry, posted["journal_entry_id"])
            lines = list(db.scalars(select(JournalLine).where(JournalLine.journal_entry_id == journal.id)))
            self.assertEqual(journal.status, "posted")
            self.assertEqual(sum(row.debit_minor for row in lines), 1250)
            self.assertEqual(sum(row.credit_minor for row in lines), 1250)
            self.assertEqual({row.account_id for row in lines}, {account_ids[2], account_ids[3]})
        with self.assertRaises(ProductionRuleError):
            post_production_waste_accounting(
                disposition_id=recovered["disposition_id"], amount_minor=1250, currency="IRR",
            )
        lost_posted = post_production_waste_accounting(
            disposition_id=lost["disposition_id"], amount_minor=750, currency="IRR",
        )
        with db_module.session_scope() as db:
            loss_lines = list(db.scalars(select(JournalLine).where(
                JournalLine.journal_entry_id == lost_posted["journal_entry_id"],
            )))
            self.assertEqual(sum(row.debit_minor for row in loss_lines), 750)
            self.assertEqual({row.account_id for row in loss_lines}, {account_ids[2], account_ids[4]})
        report = get_production_order_actual_cost_report(
            organization_id=self.org_id, production_order_id=order_id,
        )
        summary = report["waste_disposition_summary"]
        self.assertEqual(summary["recoverable_quantity"], "0.200")
        self.assertEqual(summary["nonrecoverable_quantity"], "0.300")
        self.assertEqual(summary["unclassified_quantity"], "0.000")
        with self.assertRaises(ProductionRuleError):
            record_production_waste_disposition(
                operation_id=operation_id, reference="WASTE-OVER-001",
                disposition="nonrecoverable", quantity="0.1",
            )
        with self.assertRaises(ProductionRuleError):
            inspect_recovered_scrap_lot(
                lot_id=recovered["recovered_lot_id"], outcome="accepted",
            )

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
            first = db.scalar(select(ProductionOperation).where(
                ProductionOperation.production_order_id == order_id,
                ProductionOperation.sequence_no == 1,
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


    def test_accounted_material_issue_transfers_actual_cost_from_inventory_to_wip(self):
        now = datetime.now(timezone.utc)
        with db_module.session_scope() as db:
            supplier_person = Person(person_type="company", display_name="Raw material supplier")
            ap = LedgerAccount(organization_id=self.org_id, code="2100", title="AP", account_type="liability", currency="IRR", is_active=True)
            expense = LedgerAccount(organization_id=self.org_id, code="5100", title="Purchases", account_type="expense", currency="IRR", is_active=True)
            raw_inventory = LedgerAccount(organization_id=self.org_id, code="1300", title="Raw materials", account_type="asset", currency="IRR", is_active=True)
            wip = LedgerAccount(organization_id=self.org_id, code="1305", title="Production WIP", account_type="asset", currency="IRR", is_active=True)
            db.add_all([supplier_person, ap, expense, raw_inventory, wip])
            db.flush()
            supplier_person_id = supplier_person.id
            ap_id, expense_id, raw_id, wip_id = ap.id, expense.id, raw_inventory.id, wip.id
            raw_stock = StockItem(organization_id=self.org_id, sku="BILLED-RAW", title="Billed raw fabric", base_unit="meter")
            db.add(raw_stock)
            db.flush()
            raw_stock_id = raw_stock.id
        supplier_id = create_supplier_account(
            organization_id=self.org_id, person_id=supplier_person_id,
            account_code="SUP-RAW-ISSUE", payment_terms_days=30, currency="IRR",
        )
        configure_supplier_accounting_rule(
            organization_id=self.org_id, accounts_payable_account_id=ap_id,
            purchase_expense_account_id=expense_id,
            raw_material_inventory_account_id=raw_id,
            production_wip_account_id=wip_id,
        )
        purchase_id = create_purchase_order(
            organization_id=self.org_id, supplier_account_id=supplier_id,
            order_no="PO-PROD-ISSUE-01",
            lines=[{"stock_item_id": raw_stock_id, "quantity": "5", "unit_price_minor": 1000}],
        )
        with db_module.session_scope() as db:
            po_line_id = db.scalar(select(PurchaseOrderLine.id).where(
                PurchaseOrderLine.purchase_order_id == purchase_id))
        receipt_id = receive_purchase_order(
            purchase_order_id=purchase_id, location_id=self.location_id,
            receipt_no="GRN-PROD-ISSUE-01",
            lines=[{"purchase_order_line_id": po_line_id, "quantity": "5", "lot_code": "BILLED-RAW-LOT"}],
        )
        with db_module.session_scope() as db:
            from sana_core.models import PurchaseReceiptLine
            receipt_line_id = db.scalar(select(PurchaseReceiptLine.id).where(
                PurchaseReceiptLine.receipt_id == receipt_id))
        inspect_purchase_receipt(
            receipt_id=receipt_id,
            decisions=[{"receipt_line_id": receipt_line_id, "outcome": "accepted"}],
        )
        bill_id = create_supplier_bill(
            organization_id=self.org_id, supplier_account_id=supplier_id,
            supplier_invoice_no="INV-PROD-ISSUE-01", invoice_date=now,
            purchase_order_id=purchase_id,
            lines=[{"description": "Raw fabric", "quantity": "5",
                    "unit_price_minor": 1000, "purchase_order_line_id": po_line_id}],
        )
        post_supplier_bill(bill_id)

        order_id, operation_id, requirement_id = self._make_order(
            "PROD-ACCOUNTED-ISSUE", required_quantity="5"
        )
        # The production requirement is switched to the specifically purchased item.
        with db_module.session_scope() as db:
            requirement = db.get(ProductionMaterialRequirement, requirement_id)
            requirement.stock_item_id = raw_stock_id
        reserve_production_materials(production_order_id=order_id)
        issued = issue_production_materials(production_order_id=order_id)
        self.assertEqual(issued[requirement_id], "5.000")
        with db_module.session_scope() as db:
            entries = list(db.scalars(select(JournalEntry).where(
                JournalEntry.organization_id == self.org_id,
                JournalEntry.source_type == "production_material_issue",
                JournalEntry.source_id == order_id,
            )))
            self.assertEqual(len(entries), 1)
            lines = list(db.scalars(select(JournalLine).where(
                JournalLine.journal_entry_id == entries[0].id)))
            self.assertEqual(sum(x.debit_minor for x in lines if x.account_id == wip_id), 5000)
            self.assertEqual(sum(x.credit_minor for x in lines if x.account_id == raw_id), 5000)
        self.assertEqual(issue_production_materials(production_order_id=order_id), {})
        with db_module.session_scope() as db:
            self.assertEqual(db.scalar(select(func.count(JournalEntry.id)).where(
                JournalEntry.source_type == "production_material_issue",
                JournalEntry.source_id == order_id,
            )), 1)


if __name__ == "__main__":
    unittest.main()


    def test_accounted_recovered_scrap_can_be_reused_as_material_with_cost_trace(self):
        # First production run creates a recoverable scrap lot.
        source_order = create_production_order(
            organization_id=self.org_id, order_no="PROD-SCRAP-SOURCE",
            output_stock_item_id=self.output_id, planned_quantity="1",
        )
        source_operation = add_production_operation(
            production_order_id=source_order, sequence_no=1,
            operation_code="CUT-SCRAP", title="Cutting", processing_type="cutting",
        )
        release_production_order(production_order_id=source_order)
        start_production_operation(operation_id=source_operation)
        complete_production_operation(
            operation_id=source_operation, input_quantity="1",
            output_quantity="0.5", waste_quantity="0.5",
            output_location_id=self.location_id, output_lot_code="SCRAP-SOURCE-OUTPUT",
        )
        with db_module.session_scope() as db:
            scrap_item = StockItem(
                organization_id=self.org_id, sku="SCRAP-REUSE",
                title="Recovered textile offcuts", base_unit="meter",
                item_type="raw_material",
            )
            ap = LedgerAccount(organization_id=self.org_id, code="2100", title="Payables", account_type="liability", currency="IRR")
            expense = LedgerAccount(organization_id=self.org_id, code="5100", title="Purchases", account_type="expense", currency="IRR")
            wip = LedgerAccount(organization_id=self.org_id, code="1305", title="Production WIP", account_type="asset", currency="IRR")
            scrap_asset = LedgerAccount(organization_id=self.org_id, code="1310", title="Recoverable scrap", account_type="asset", currency="IRR")
            waste_expense = LedgerAccount(organization_id=self.org_id, code="5205", title="Production waste", account_type="expense", currency="IRR")
            db.add_all([scrap_item, ap, expense, wip, scrap_asset, waste_expense])
            db.flush()
            scrap_item_id = scrap_item.id
            account_ids = (ap.id, expense.id, wip.id, scrap_asset.id, waste_expense.id)
        from sana_core.payables import configure_supplier_accounting_rule
        configure_supplier_accounting_rule(
            organization_id=self.org_id,
            accounts_payable_account_id=account_ids[0],
            purchase_expense_account_id=account_ids[1],
            production_wip_account_id=account_ids[2],
            production_waste_expense_account_id=account_ids[4],
            recoverable_waste_inventory_account_id=account_ids[3],
        )
        disposition = record_production_waste_disposition(
            operation_id=source_operation, reference="SCRAP-TO-REUSE-001",
            disposition="recoverable", quantity="0.5",
            recovered_stock_item_id=scrap_item_id,
            recovery_location_id=self.location_id,
        )
        inspect_recovered_scrap_lot(
            lot_id=disposition["recovered_lot_id"], outcome="accepted",
        )
        waste_post = post_production_waste_accounting(
            disposition_id=disposition["disposition_id"],
            amount_minor=1000, currency="IRR",
        )

        # A second production order consumes the recovered lot. Its exact
        # carrying value moves from scrap inventory to the new order's WIP.
        reuse_order = create_production_order(
            organization_id=self.org_id, order_no="PROD-SCRAP-REUSE",
            output_stock_item_id=self.output_id, planned_quantity="0.5",
        )
        reuse_operation = add_production_operation(
            production_order_id=reuse_order, sequence_no=1,
            operation_code="REUSE-CUT", title="Reuse recovered offcuts",
            processing_type="cutting",
        )
        requirement = add_material_requirement(
            production_order_id=reuse_order, stock_item_id=scrap_item_id,
            required_quantity="0.5", base_unit="meter",
        )
        release_production_order(production_order_id=reuse_order)
        reserved = reserve_production_materials(production_order_id=reuse_order)
        self.assertEqual(reserved["reserved_by_requirement"][requirement], "0.500")
        issued = issue_production_materials(production_order_id=reuse_order)
        self.assertEqual(issued[requirement], "0.500")

        with db_module.session_scope() as db:
            lot = db.get(InventoryLot, disposition["recovered_lot_id"])
            self.assertEqual(lot.quantity_on_hand, Decimal("0.000"))
            movement = db.scalar(select(InventoryMovement).where(
                InventoryMovement.lot_id == lot.id,
                InventoryMovement.movement_type == "production_issue",
            ))
            self.assertEqual(movement.quantity_delta, Decimal("-0.500"))
            journal = db.scalar(select(JournalEntry).where(
                JournalEntry.source_type == "production_material_issue",
                JournalEntry.source_id == reuse_order,
            ))
            self.assertIsNotNone(journal)
            lines = list(db.scalars(select(JournalLine).where(
                JournalLine.journal_entry_id == journal.id,
            )))
            self.assertEqual(sum(line.debit_minor for line in lines), 1000)
            self.assertEqual(sum(line.credit_minor for line in lines), 1000)
            self.assertEqual(
                {line.account_id for line in lines},
                {account_ids[2], account_ids[3]},
            )
            audit = db.scalar(select(AuditEvent).where(
                AuditEvent.event_code == "production.materials.accounted_issue",
                AuditEvent.entity_id == reuse_order,
            ))
            self.assertEqual(audit.details["lot_allocations"][0]["source"], "recovered_scrap")
            self.assertEqual(audit.details["lot_allocations"][0]["waste_disposition_id"], disposition["disposition_id"])
            self.assertIsNotNone(db.get(JournalEntry, waste_post["journal_entry_id"]))
