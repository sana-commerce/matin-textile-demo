import unittest
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import sana_core.db as db_module
from sana_core.models import (
    Base, CustomerAccount, InventoryLot, InventoryMovement, InventoryReservation,
    JournalEntry, JournalLine, LedgerAccount, Organization, Person,
    ProductionOperation, ProductionOrder, ProductionWasteDisposition,
    RecoveredScrapStockExit, SalesInvoice, StockItem, StockLocation, ProductionMaterialRequirement,
    SupplierAccountingRule,
)
from sana_core.sales import (
    add_sales_order_line, confirm_sales_order, configure_sales_invoice_accounting,
    create_sales_order, issue_sales_invoice, post_sales_invoice_journal,
)
from sana_core.recovered_scrap import (
    get_production_waste_lifecycle_report, post_recovered_scrap_non_sale_exit, post_recovered_scrap_sale_cogs,
)


class RecoveredScrapExitTests(unittest.TestCase):
    def setUp(self):
        self.previous_engine, self.previous_factory = db_module._engine, db_module._factory
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        db_module._engine = self.engine
        db_module._factory = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False)
        Base.metadata.create_all(self.engine)
        with db_module.session_scope() as db:
            org = Organization(code="SCRAP-EXIT", legal_name="Scrap Exit", display_name="Scrap Exit")
            person = Person(person_type="individual", display_name="Scrap Buyer")
            db.add_all([org, person])
            db.flush()
            self.org_id = org.id
            customer = CustomerAccount(
                organization_id=org.id, person_id=person.id, account_code="C-1",
                relationship_type="customer", relationship_status="active",
                credit_limit_minor=0, credit_currency="IRR", credit_control_enabled=False,
                payment_terms_days=0,
            )
            item = StockItem(organization_id=org.id, sku="SCRAP-1", title="Recovered offcuts",
                             item_type="raw_material", base_unit="meter")
            location = StockLocation(organization_id=org.id, code="WH", name="Warehouse")
            accounts = [
                LedgerAccount(organization_id=org.id, code="AP", title="Payables", account_type="liability", currency="IRR"),
                LedgerAccount(organization_id=org.id, code="PUR", title="Purchases", account_type="expense", currency="IRR"),
                LedgerAccount(organization_id=org.id, code="SCRAP", title="Scrap inventory", account_type="asset", currency="IRR"),
                LedgerAccount(organization_id=org.id, code="WASTE", title="Scrap exit expense", account_type="expense", currency="IRR"),
                LedgerAccount(organization_id=org.id, code="AR", title="Receivables", account_type="asset", currency="IRR"),
                LedgerAccount(organization_id=org.id, code="REV", title="Sales revenue", account_type="revenue", currency="IRR"),
                LedgerAccount(organization_id=org.id, code="COGS", title="Scrap COGS", account_type="expense", currency="IRR"),
            ]
            db.add_all([customer, item, location, *accounts])
            db.flush()
            self.customer_id, self.person_id, self.item_id, self.location_id = customer.id, person.id, item.id, location.id
            self.account_ids = {a.code: a.id for a in accounts}
            lot = InventoryLot(
                organization_id=org.id, stock_item_id=item.id, location_id=location.id,
                lot_code="SCRAP-LOT-1", quantity_received=Decimal("10"),
                quantity_on_hand=Decimal("10"), quantity_reserved=Decimal("0"),
                quality_status="available", received_at=datetime.now(timezone.utc),
            )
            order = ProductionOrder(
                organization_id=org.id, order_no="SOURCE-1", output_stock_item_id=item.id,
                planned_quantity=Decimal("1"), base_unit="meter", status="completed",
            )
            db.add_all([lot, order])
            db.flush()
            operation = ProductionOperation(
                production_order_id=order.id, sequence_no=1, operation_code="CUT",
                title="Cutting", processing_type="cutting", status="completed",
                waste_quantity=Decimal("10"),
            )
            source_journal = JournalEntry(
                organization_id=org.id, entry_no="WASTE-CAP-1",
                entry_date=datetime.now(timezone.utc), description="Initial scrap capitalization",
                status="posted", source_type="test", source_id="1", posted_at=datetime.now(timezone.utc),
            )
            db.add_all([operation, source_journal])
            db.flush()
            disposition = ProductionWasteDisposition(
                organization_id=org.id, operation_id=operation.id, reference="SCRAP-REF-1",
                disposition="recoverable", quantity=Decimal("10"),
                recovered_stock_item_id=item.id, recovered_lot_id=lot.id,
                valuation_amount_minor=1000, currency="IRR",
                accounting_journal_entry_id=source_journal.id,
            )
            db.add(disposition)
            db.add(SupplierAccountingRule(
                organization_id=org.id, accounts_payable_account_id=self.account_ids["AP"],
                purchase_expense_account_id=self.account_ids["PUR"],
                recoverable_waste_inventory_account_id=self.account_ids["SCRAP"],
                production_waste_expense_account_id=self.account_ids["WASTE"],
                is_active=True,
            ))
            self.lot_id, self.disposition_id = lot.id, disposition.id

    def tearDown(self):
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()
        db_module._engine, db_module._factory = self.previous_engine, self.previous_factory

    def test_non_sale_exit_reduces_stock_and_posts_balanced_writeoff(self):
        # Simulate two meters already consumed by a later production order.
        with db_module.session_scope() as db:
            consumer = ProductionOrder(
                organization_id=self.org_id, order_no="CONSUMER-1",
                output_stock_item_id=self.item_id, planned_quantity=Decimal("1"),
                base_unit="meter", status="in_progress",
            )
            db.add(consumer)
            db.flush()
            requirement = ProductionMaterialRequirement(
                production_order_id=consumer.id, stock_item_id=self.item_id,
                required_quantity=Decimal("2"), issued_quantity=Decimal("2"),
                base_unit="meter",
            )
            db.add(requirement)
            db.flush()
            db.add(InventoryMovement(
                organization_id=self.org_id, lot_id=self.lot_id,
                movement_type="production_issue", quantity_delta=Decimal("-2"),
                source_type="production_material_requirement", source_id=requirement.id,
                occurred_at=datetime.now(timezone.utc),
            ))
            db.get(InventoryLot, self.lot_id).quantity_on_hand = Decimal("8")
        result = post_recovered_scrap_non_sale_exit(
            lot_id=self.lot_id, quantity="2", reference="SCRAP-DISPOSE-1",
            exit_type="disposal", reason="Damaged during storage",
        )
        self.assertEqual(result["amount_minor"], 200)
        with db_module.session_scope() as db:
            lot = db.get(InventoryLot, self.lot_id)
            self.assertEqual(lot.quantity_on_hand, Decimal("6.000"))
            exit_record = db.get(RecoveredScrapStockExit, result["exit_id"])
            self.assertEqual(exit_record.quantity, Decimal("2.000"))
            lines = list(db.scalars(select(JournalLine).where(
                JournalLine.journal_entry_id == result["journal_entry_id"]
            )))
            self.assertEqual(sum(x.debit_minor for x in lines), 200)
            self.assertEqual(sum(x.credit_minor for x in lines), 200)
        report = get_production_waste_lifecycle_report(organization_id=self.org_id)
        scrap = report["operations"][0]["dispositions"][0]
        self.assertEqual(scrap["reused_quantity"], "2.000")
        self.assertEqual(scrap["other_exit_quantity"], "2.000")
        self.assertEqual(scrap["remaining_carrying_value_minor"], 600)
        self.assertEqual(report["summary"]["unclassified_quantity"], "0")

    def test_sale_uses_standard_invoice_then_posts_scrap_cogs_and_dispatch(self):
        configure_sales_invoice_accounting(
            organization_id=self.org_id, receivable_account_id=self.account_ids["AR"],
            sales_revenue_account_id=self.account_ids["REV"],
            recovered_scrap_cogs_expense_account_id=self.account_ids["COGS"],
        )
        order_id = create_sales_order(
            organization_id=self.org_id, customer_account_id=self.customer_id,
            order_no="SCRAP-SALE-1", currency="IRR",
        )
        add_sales_order_line(order_id=order_id, stock_item_id=self.item_id,
                             quantity="3", unit_price_minor=500)
        confirm_sales_order(order_id=order_id)
        invoice_id = issue_sales_invoice(order_id=order_id)
        post_sales_invoice_journal(invoice_id=invoice_id)
        cogs_journal_id = post_recovered_scrap_sale_cogs(invoice_id=invoice_id)
        self.assertEqual(post_recovered_scrap_sale_cogs(invoice_id=invoice_id), cogs_journal_id)
        with db_module.session_scope() as db:
            lot = db.get(InventoryLot, self.lot_id)
            self.assertEqual(lot.quantity_on_hand, Decimal("7.000"))
            self.assertEqual(lot.quantity_reserved, Decimal("0.000"))
            exits = list(db.scalars(select(RecoveredScrapStockExit).where(
                RecoveredScrapStockExit.invoice_id == invoice_id
            )))
            self.assertEqual(len(exits), 1)
            self.assertEqual(exits[0].amount_minor, 300)
            movement = db.scalar(select(InventoryMovement).where(
                InventoryMovement.source_type == "sales_invoice",
                InventoryMovement.source_id == invoice_id,
            ))
            self.assertEqual(movement.quantity_delta, Decimal("-3.000"))
            lines = list(db.scalars(select(JournalLine).where(
                JournalLine.journal_entry_id == cogs_journal_id
            )))
            self.assertEqual(sum(x.debit_minor for x in lines), 300)
            self.assertEqual(sum(x.credit_minor for x in lines), 300)


if __name__ == "__main__":
    unittest.main()
