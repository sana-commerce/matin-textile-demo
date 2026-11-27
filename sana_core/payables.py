"""Supplier bill recognition, payable aging and cash/bank settlement."""
from __future__ import annotations
from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from sqlalchemy import func, select
from .db import session_scope
from .models import (
    AuditEvent, InventoryLot, JournalEntry, JournalLine, LedgerAccount, PurchaseOrderLine,
    PurchaseReceipt, PurchaseReceiptLine, SupplierAccount, SupplierAccountingRule,
    SupplierBill, SupplierBillLine, SupplierPayment, SupplierPaymentAllocation,
    SupplierCreditNote, SupplierReturn, SupplierReturnLine, TreasuryCheck, Person,
    ProductionSubcontractorDispatch, ThirdPartyPayment,
)


class PayablesRuleError(ValueError):
    """Supplier invoice or settlement violates an AP business rule."""


def _money(value, label):
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise PayablesRuleError(f"{label} must be a non-negative integer minor-unit amount.")
    return value


def _posted_supplier_credits(db, bill_id: str) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(SupplierCreditNote.total_minor), 0)).where(
        SupplierCreditNote.supplier_bill_id == bill_id,
        SupplierCreditNote.status == "posted",
    )) or 0)


def _posted_supplier_payments(db, bill_id: str) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(SupplierPaymentAllocation.amount_minor), 0))
        .join(SupplierPayment, SupplierPayment.id == SupplierPaymentAllocation.payment_id)
        .where(SupplierPaymentAllocation.supplier_bill_id == bill_id,
               SupplierPayment.status == "posted")) or 0)


def _reserved_supplier_payments(db, bill_id: str) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(SupplierPaymentAllocation.amount_minor), 0))
        .join(SupplierPayment, SupplierPayment.id == SupplierPaymentAllocation.payment_id)
        .where(SupplierPaymentAllocation.supplier_bill_id == bill_id,
               SupplierPayment.status == "pending_clear")) or 0)


def _validate_return_bill_link(db, *, bill, supplier_account_id: str, return_id: str) -> int:
    """Validate exact PO provenance and return the maximum creditable goods value."""
    if not bill.purchase_order_id:
        raise PayablesRuleError("A return-linked credit note requires a bill matched to a purchase order.")
    returned = db.scalar(select(SupplierReturn).where(
        SupplierReturn.id == return_id,
        SupplierReturn.organization_id == bill.organization_id,
        SupplierReturn.supplier_account_id == supplier_account_id,
        SupplierReturn.status == "posted",
    ).with_for_update())
    if returned is None:
        raise PayablesRuleError("A linked credit note requires a posted physical return from the same supplier.")
    rows = list(db.execute(
        select(
            PurchaseOrderLine.purchase_order_id,
            PurchaseOrderLine.id,
            SupplierReturnLine.quantity,
        )
        .join(PurchaseReceiptLine, PurchaseReceiptLine.purchase_order_line_id == PurchaseOrderLine.id)
        .join(PurchaseReceipt, PurchaseReceipt.id == PurchaseReceiptLine.receipt_id)
        .join(InventoryLot, InventoryLot.id == PurchaseReceiptLine.inventory_lot_id)
        .join(SupplierReturnLine, SupplierReturnLine.inventory_lot_id == InventoryLot.id)
        .where(
            SupplierReturnLine.supplier_return_id == return_id,
            PurchaseReceipt.status == "inspection_completed",
            PurchaseReceipt.organization_id == bill.organization_id,
        )
    ))
    origin_order_ids = {row[0] for row in rows}
    billed_lines = list(db.scalars(select(SupplierBillLine).where(
        SupplierBillLine.supplier_bill_id == bill.id,
        SupplierBillLine.purchase_order_line_id.is_not(None),
    )))
    billed_by_po_line = {line.purchase_order_line_id: line for line in billed_lines}
    if not origin_order_ids or origin_order_ids != {bill.purchase_order_id}:
        raise PayablesRuleError(
            "The physical return must contain only goods received against this exact supplier bill purchase order."
        )
    returned_quantities: dict[str, Decimal] = {}
    for _, po_line_id, quantity in rows:
        if po_line_id not in billed_by_po_line:
            raise PayablesRuleError("The physical return includes a purchase-order line not billed on this supplier invoice.")
        returned_quantities[po_line_id] = returned_quantities.get(po_line_id, Decimal("0")) + Decimal(str(quantity))
    returned_value = 0
    for po_line_id, quantity in returned_quantities.items():
        bill_line = billed_by_po_line[po_line_id]
        if quantity > Decimal(str(bill_line.quantity)):
            raise PayablesRuleError("Returned quantity exceeds the quantity billed on this supplier invoice.")
        returned_value += int((quantity * int(bill_line.unit_price_minor)).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        ))
    return returned_value


def configure_supplier_accounting_rule(
    *, organization_id: str, accounts_payable_account_id: str,
    purchase_expense_account_id: str, tax_receivable_account_id: str | None = None,
    cash_account_id: str | None = None, bank_account_id: str | None = None,
    production_wip_account_id: str | None = None,
    raw_material_inventory_account_id: str | None = None,
    purchase_price_variance_account_id: str | None = None,
    finished_goods_inventory_account_id: str | None = None,
    production_waste_expense_account_id: str | None = None,
    recoverable_waste_inventory_account_id: str | None = None,
) -> str:
    ids = {accounts_payable_account_id, purchase_expense_account_id}
    ids.update(x for x in [tax_receivable_account_id, cash_account_id, bank_account_id,
                           production_wip_account_id, raw_material_inventory_account_id,
                           finished_goods_inventory_account_id, production_waste_expense_account_id, recoverable_waste_inventory_account_id, purchase_price_variance_account_id] if x)
    if accounts_payable_account_id == purchase_expense_account_id:
        raise PayablesRuleError("Accounts payable and purchase expense must be different ledger accounts.")
    if production_wip_account_id and production_wip_account_id in {accounts_payable_account_id, purchase_expense_account_id}:
        raise PayablesRuleError("Production WIP must use a separate asset account.")
    if raw_material_inventory_account_id and raw_material_inventory_account_id in {
        accounts_payable_account_id, purchase_expense_account_id, production_wip_account_id,
    }:
        raise PayablesRuleError("Raw-material inventory must use a distinct asset account.")
    with session_scope() as db:
        accounts = list(db.scalars(select(LedgerAccount).where(
            LedgerAccount.id.in_(ids), LedgerAccount.organization_id == organization_id,
            LedgerAccount.is_active.is_(True),
        )))
        if len({a.id for a in accounts}) != len(ids):
            raise PayablesRuleError("Every mapped ledger account must be active and belong to this organization.")
        currencies = {a.currency for a in accounts}
        if len(currencies) != 1:
            raise PayablesRuleError("All supplier accounting mappings must use one currency.")
        account_types = {a.id: a.account_type for a in accounts}
        for account_id, label in (
            (production_wip_account_id, "Production WIP"),
            (raw_material_inventory_account_id, "Raw-material inventory"),
            (finished_goods_inventory_account_id, "Finished-goods inventory"),
            (recoverable_waste_inventory_account_id, "Recoverable waste inventory"),
        ):
            if account_id and account_types[account_id] != "asset":
                raise PayablesRuleError(f"The {label} account must be an asset account.")
        if purchase_price_variance_account_id and account_types[purchase_price_variance_account_id] != "expense":
            raise PayablesRuleError("The purchase price variance account must be an expense account.")
        if production_waste_expense_account_id and account_types[production_waste_expense_account_id] != "expense":
            raise PayablesRuleError("The production waste account must be an expense account.")
        if recoverable_waste_inventory_account_id and recoverable_waste_inventory_account_id == production_wip_account_id:
            raise PayablesRuleError("Recoverable waste inventory and WIP must use distinct asset accounts.")
        if recoverable_waste_inventory_account_id and account_types[recoverable_waste_inventory_account_id] != "asset":
            raise PayablesRuleError("Recoverable waste inventory account must be an asset account.")
        if finished_goods_inventory_account_id and finished_goods_inventory_account_id == production_wip_account_id:
            raise PayablesRuleError("WIP and finished-goods inventory must use distinct asset accounts.")
        rule = db.scalar(select(SupplierAccountingRule).where(
            SupplierAccountingRule.organization_id == organization_id
        ).with_for_update())
        if rule is None:
            rule = SupplierAccountingRule(organization_id=organization_id,
                accounts_payable_account_id=accounts_payable_account_id,
                purchase_expense_account_id=purchase_expense_account_id,
                production_wip_account_id=production_wip_account_id,
                raw_material_inventory_account_id=raw_material_inventory_account_id,
                finished_goods_inventory_account_id=finished_goods_inventory_account_id,
                production_waste_expense_account_id=production_waste_expense_account_id,
                recoverable_waste_inventory_account_id=recoverable_waste_inventory_account_id,
                purchase_price_variance_account_id=purchase_price_variance_account_id,
                tax_receivable_account_id=tax_receivable_account_id,
                cash_account_id=cash_account_id, bank_account_id=bank_account_id,
                is_active=True)
            db.add(rule)
        else:
            rule.accounts_payable_account_id = accounts_payable_account_id
            rule.purchase_expense_account_id = purchase_expense_account_id
            rule.production_wip_account_id = production_wip_account_id
            rule.raw_material_inventory_account_id = raw_material_inventory_account_id
            rule.finished_goods_inventory_account_id = finished_goods_inventory_account_id
            rule.production_waste_expense_account_id = production_waste_expense_account_id
            rule.recoverable_waste_inventory_account_id = recoverable_waste_inventory_account_id
            rule.purchase_price_variance_account_id = purchase_price_variance_account_id
            rule.tax_receivable_account_id = tax_receivable_account_id
            rule.cash_account_id = cash_account_id
            rule.bank_account_id = bank_account_id
            rule.is_active = True
        db.flush()
        return rule.id


def create_supplier_bill(
    *, organization_id: str, supplier_account_id: str, supplier_invoice_no: str,
    invoice_date: datetime, lines: list[dict], tax_minor: int = 0,
    due_date: datetime | None = None, purchase_order_id: str | None = None,
    created_by: str | None = None, memo: str | None = None,
) -> str:
    number = (supplier_invoice_no or "").strip()
    tax = _money(tax_minor, "Tax")
    if not number or not lines:
        raise PayablesRuleError("Supplier invoice number and at least one line are required.")
    with session_scope() as db:
        supplier = db.scalar(select(SupplierAccount).where(
            SupplierAccount.id == supplier_account_id,
            SupplierAccount.organization_id == organization_id,
            SupplierAccount.is_active.is_(True),
        ).with_for_update())
        if supplier is None:
            raise PayablesRuleError("Active supplier was not found in this organization.")
        order = None
        if purchase_order_id:
            from .models import PurchaseOrder
            order = db.scalar(select(PurchaseOrder).where(
                PurchaseOrder.id == purchase_order_id,
                PurchaseOrder.organization_id == organization_id,
                PurchaseOrder.supplier_account_id == supplier_account_id,
            ).with_for_update())
            if order is None:
                raise PayablesRuleError("Purchase order must belong to this supplier and organization.")
            if order.currency != supplier.currency:
                raise PayablesRuleError("Purchase order and supplier currencies do not match.")
        bill = SupplierBill(
            organization_id=organization_id, supplier_account_id=supplier_account_id,
            purchase_order_id=purchase_order_id, supplier_invoice_no=number,
            invoice_date=invoice_date, due_date=due_date or invoice_date + timedelta(days=supplier.payment_terms_days),
            currency=supplier.currency, subtotal_minor=0, tax_minor=tax, total_minor=0,
            status="draft", created_by=created_by, memo=memo,
        )
        db.add(bill)
        db.flush()
        subtotal = 0
        seen_purchase_order_lines = set()
        for item in lines:
            description = (item.get("description") or "").strip()
            qty = Decimal(str(item.get("quantity", 0)))
            price = _money(item.get("unit_price_minor"), "Unit price")
            if not description or not qty.is_finite() or qty <= 0:
                raise PayablesRuleError("Each bill line requires a description and positive quantity.")
            po_line_id = item.get("purchase_order_line_id")
            subcontractor_dispatch_id = item.get("production_subcontractor_dispatch_id")
            if po_line_id and subcontractor_dispatch_id:
                raise PayablesRuleError("A bill line cannot link both a purchase-order line and a subcontractor dispatch.")
            if subcontractor_dispatch_id:
                if purchase_order_id or qty != Decimal("1"):
                    raise PayablesRuleError("A subcontractor service line must be a standalone one-unit line without a purchase order.")
                dispatch = db.scalar(select(ProductionSubcontractorDispatch).where(
                    ProductionSubcontractorDispatch.id == subcontractor_dispatch_id,
                    ProductionSubcontractorDispatch.organization_id == organization_id,
                ).with_for_update())
                if dispatch is None or dispatch.subcontractor_person_id != supplier.person_id:
                    raise PayablesRuleError("Subcontractor dispatch must belong to this supplier and organization.")
                if dispatch.currency != supplier.currency:
                    raise PayablesRuleError("Subcontractor dispatch and supplier invoice currencies do not match.")
                if db.scalar(select(SupplierBillLine.id).join(
                    SupplierBill, SupplierBill.id == SupplierBillLine.supplier_bill_id
                ).where(
                    SupplierBillLine.production_subcontractor_dispatch_id == dispatch.id,
                    SupplierBill.status != "cancelled",
                ).limit(1)):
                    raise PayablesRuleError("This subcontractor dispatch is already linked to a supplier invoice.")
            if po_line_id:
                po_line = db.scalar(select(PurchaseOrderLine).where(
                    PurchaseOrderLine.id == po_line_id,
                    PurchaseOrderLine.purchase_order_id == purchase_order_id,
                ).with_for_update()) if purchase_order_id else None
                if po_line is None:
                    raise PayablesRuleError("Matched purchase-order line is not part of this bill's order.")
                if po_line_id in seen_purchase_order_lines:
                    raise PayablesRuleError("A purchase-order line may appear only once on a supplier bill.")
                seen_purchase_order_lines.add(po_line_id)
                received = db.scalar(select(func.coalesce(func.sum(PurchaseReceiptLine.quantity), 0))
                    .join(PurchaseReceipt, PurchaseReceipt.id == PurchaseReceiptLine.receipt_id)
                    .where(PurchaseReceiptLine.purchase_order_line_id == po_line_id,
                           PurchaseReceipt.status != "cancelled")) or 0
                already_billed = db.scalar(select(func.coalesce(func.sum(SupplierBillLine.quantity), 0))
                    .join(SupplierBill, SupplierBill.id == SupplierBillLine.supplier_bill_id)
                    .where(SupplierBillLine.purchase_order_line_id == po_line_id,
                           SupplierBill.status != "cancelled")) or 0
                if Decimal(str(already_billed)) + qty > Decimal(str(received)):
                    raise PayablesRuleError("Billed quantity cannot exceed the cumulative received quantity.")
                if po_line.stock_item_id is None:
                    raise PayablesRuleError("Invalid purchase-order line.")
            elif purchase_order_id:
                raise PayablesRuleError("Every line on a purchase-order bill must be matched to an order line.")
            line_total = int((qty * price).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
            subtotal += line_total
            db.add(SupplierBillLine(supplier_bill_id=bill.id,
                purchase_order_line_id=po_line_id,
                production_subcontractor_dispatch_id=subcontractor_dispatch_id,
                description=description, quantity=qty, unit_price_minor=price, line_total_minor=line_total))
        bill.subtotal_minor = subtotal
        bill.total_minor = subtotal + tax
        if bill.total_minor <= 0:
            raise PayablesRuleError("Supplier bill total must be positive.")
        db.add(AuditEvent(organization_id=organization_id, actor_user_id=created_by,
            event_code="payables.supplier_bill.created", entity_type="supplier_bill",
            entity_id=bill.id, details={"invoice_no": number, "total_minor": bill.total_minor}))
        return bill.id


def post_supplier_bill(bill_id: str, created_by: str | None = None) -> str:
    with session_scope() as db:
        bill = db.scalar(select(SupplierBill).where(SupplierBill.id == bill_id).with_for_update())
        if bill is None:
            raise PayablesRuleError("Supplier bill was not found.")
        if bill.accounting_journal_entry_id:
            return bill.accounting_journal_entry_id
        if bill.status != "draft":
            raise PayablesRuleError("Only draft supplier bills can be posted.")
        rule = db.scalar(select(SupplierAccountingRule).where(
            SupplierAccountingRule.organization_id == bill.organization_id,
            SupplierAccountingRule.is_active.is_(True)))
        if rule is None:
            raise PayablesRuleError("Configure supplier accounting mappings before posting bills.")
        mapped_ids = {rule.accounts_payable_account_id, rule.purchase_expense_account_id}
        mapped_ids.update(x for x in [
            rule.tax_receivable_account_id, rule.production_wip_account_id,
            rule.raw_material_inventory_account_id, rule.purchase_price_variance_account_id,
        ] if x)
        accounts = {a.id: a for a in db.scalars(select(LedgerAccount).where(
            LedgerAccount.id.in_(mapped_ids),
            LedgerAccount.organization_id == bill.organization_id,
            LedgerAccount.is_active.is_(True)))}
        if rule.accounts_payable_account_id not in accounts or rule.purchase_expense_account_id not in accounts:
            raise PayablesRuleError("AP and purchase expense accounts must be active in this organization.")
        if rule.production_wip_account_id and (
            rule.production_wip_account_id not in accounts
            or accounts[rule.production_wip_account_id].account_type != "asset"
        ):
            raise PayablesRuleError("Production WIP asset account must be active in this organization.")
        if rule.purchase_price_variance_account_id and (
            rule.purchase_price_variance_account_id not in accounts
            or accounts[rule.purchase_price_variance_account_id].account_type != "expense"
        ):
            raise PayablesRuleError("Purchase price variance account must be an active expense account.")
        if rule.raw_material_inventory_account_id and (
            rule.raw_material_inventory_account_id not in accounts
            or accounts[rule.raw_material_inventory_account_id].account_type != "asset"
        ):
            raise PayablesRuleError("Raw-material inventory account must be an active asset in this organization.")
        if any(a.currency != bill.currency for a in accounts.values()):
            raise PayablesRuleError("Bill currency must match all mapped ledger accounts.")
        if bill.tax_minor and (not rule.tax_receivable_account_id or rule.tax_receivable_account_id not in accounts):
            raise PayablesRuleError("A tax-receivable account is required for taxable supplier bills.")
        entry = JournalEntry(organization_id=bill.organization_id,
            entry_no=f"AP-{bill.id}", entry_date=bill.invoice_date,
            description=f"Supplier invoice {bill.supplier_invoice_no}", status="draft",
            source_type="supplier_bill", source_id=bill.id, created_by=created_by)
        db.add(entry)
        db.flush()
        bill_lines = list(db.scalars(select(SupplierBillLine).where(
            SupplierBillLine.supplier_bill_id == bill.id
        )))
        wip_cost_minor = 0
        raw_material_cost_minor = 0
        purchase_price_variance_minor = 0
        if rule.production_wip_account_id:
            wip_cost_minor = sum(
                line.line_total_minor for line in bill_lines
                if line.production_subcontractor_dispatch_id is not None
            )
        if rule.raw_material_inventory_account_id:
            from .models import PurchaseOrder
            for line in bill_lines:
                if line.purchase_order_line_id is None:
                    continue
                po_line = db.get(PurchaseOrderLine, line.purchase_order_line_id)
                if po_line is None:
                    raise PayablesRuleError("The supplier invoice line has no valid purchase-order valuation.")
                accepted = db.scalar(select(func.coalesce(func.sum(PurchaseReceiptLine.accepted_quantity), 0))
                    .join(PurchaseReceipt, PurchaseReceipt.id == PurchaseReceiptLine.receipt_id)
                    .where(
                        PurchaseReceiptLine.purchase_order_line_id == po_line.id,
                        PurchaseReceipt.organization_id == bill.organization_id,
                        PurchaseReceipt.status == "inspection_completed",
                    )) or 0
                already_posted = db.scalar(select(func.coalesce(func.sum(SupplierBillLine.quantity), 0))
                    .join(SupplierBill, SupplierBill.id == SupplierBillLine.supplier_bill_id)
                    .where(
                        SupplierBillLine.purchase_order_line_id == po_line.id,
                        SupplierBill.id != bill.id,
                        SupplierBill.status == "posted",
                    )) or 0
                if Decimal(str(already_posted)) + Decimal(str(line.quantity)) > Decimal(str(accepted)):
                    raise PayablesRuleError(
                        "A goods invoice can be capitalized only for quality-accepted quantities not already invoiced."
                    )
                po_value = int((Decimal(str(line.quantity)) * Decimal(int(po_line.unit_price_minor))).quantize(
                    Decimal("1"), rounding=ROUND_HALF_UP
                ))
                raw_material_cost_minor += po_value
                purchase_price_variance_minor += int(line.line_total_minor) - po_value
        if purchase_price_variance_minor and not rule.purchase_price_variance_account_id:
            raise PayablesRuleError(
                "Configure a purchase price variance expense account before posting supplier invoices whose goods prices differ from the purchase order."
            )
        expense_cost_minor = bill.subtotal_minor - wip_cost_minor - raw_material_cost_minor - purchase_price_variance_minor
        if wip_cost_minor:
            db.add(JournalLine(journal_entry_id=entry.id,
                account_id=rule.production_wip_account_id,
                description="Outsourced production work-in-progress",
                debit_minor=wip_cost_minor, credit_minor=0, currency=bill.currency))
        if raw_material_cost_minor:
            db.add(JournalLine(journal_entry_id=entry.id,
                account_id=rule.raw_material_inventory_account_id,
                description="Received and quality-approved raw materials",
                debit_minor=raw_material_cost_minor, credit_minor=0, currency=bill.currency))
        if expense_cost_minor:
            db.add(JournalLine(journal_entry_id=entry.id, account_id=rule.purchase_expense_account_id,
                description="Supplier purchases and non-stock services",
                debit_minor=expense_cost_minor, credit_minor=0, currency=bill.currency))
        if purchase_price_variance_minor > 0:
            db.add(JournalLine(journal_entry_id=entry.id,
                account_id=rule.purchase_price_variance_account_id,
                description="Unfavorable purchase price variance",
                debit_minor=purchase_price_variance_minor, credit_minor=0, currency=bill.currency))
        elif purchase_price_variance_minor < 0:
            db.add(JournalLine(journal_entry_id=entry.id,
                account_id=rule.purchase_price_variance_account_id,
                description="Favorable purchase price variance",
                debit_minor=0, credit_minor=-purchase_price_variance_minor, currency=bill.currency))
        if bill.tax_minor:
            db.add(JournalLine(journal_entry_id=entry.id, account_id=rule.tax_receivable_account_id,
                description="Recoverable purchase tax", debit_minor=bill.tax_minor,
                credit_minor=0, currency=bill.currency))
        db.add(JournalLine(journal_entry_id=entry.id, account_id=rule.accounts_payable_account_id,
            description="Supplier payable", debit_minor=0,
            credit_minor=bill.total_minor, currency=bill.currency))
        bill.accounting_journal_entry_id = entry.id
        bill.status = "posted"
        entry.status = "posted"
        entry.posted_at = datetime.now(timezone.utc)
        db.add(AuditEvent(organization_id=bill.organization_id, actor_user_id=created_by,
            event_code="payables.supplier_bill.posted", entity_type="supplier_bill",
            entity_id=bill.id, details={"journal_entry_id": entry.id, "total_minor": bill.total_minor,
                "production_wip_minor": wip_cost_minor, "raw_material_inventory_minor": raw_material_cost_minor, "purchase_price_variance_minor": purchase_price_variance_minor, "purchase_expense_minor": expense_cost_minor}))
        return entry.id


def pay_supplier_bills(
    *, organization_id: str, supplier_account_id: str, payment_no: str,
    payment_date: datetime, method: str, allocations: list[dict],
    created_by: str | None = None, memo: str | None = None,
) -> str:
    if method not in {"cash", "bank_transfer"} or not allocations:
        raise PayablesRuleError("Payment method must be cash or bank_transfer and at least one bill allocation is required.")
    bill_ids = [item.get("supplier_bill_id") for item in allocations]
    if any(not value for value in bill_ids) or len(set(bill_ids)) != len(bill_ids):
        raise PayablesRuleError("Each supplier bill may appear only once in a payment allocation.")
    number = (payment_no or "").strip()
    if not number:
        raise PayablesRuleError("Payment number is required.")
    with session_scope() as db:
        supplier = db.scalar(select(SupplierAccount).where(
            SupplierAccount.id == supplier_account_id,
            SupplierAccount.organization_id == organization_id,
            SupplierAccount.is_active.is_(True)))
        if supplier is None:
            raise PayablesRuleError("Supplier account was not found.")
        rule = db.scalar(select(SupplierAccountingRule).where(
            SupplierAccountingRule.organization_id == organization_id,
            SupplierAccountingRule.is_active.is_(True)))
        if rule is None:
            raise PayablesRuleError("Supplier accounting rule is not configured.")
        cash_id = rule.cash_account_id if method == "cash" else rule.bank_account_id
        if not cash_id:
            raise PayablesRuleError("Configure the matching cash/bank account before settlement.")
        account = db.scalar(select(LedgerAccount).where(
            LedgerAccount.id == cash_id, LedgerAccount.organization_id == organization_id,
            LedgerAccount.is_active.is_(True), LedgerAccount.currency == supplier.currency))
        if account is None:
            raise PayablesRuleError("Payment account must be active and match supplier currency.")
        payment = SupplierPayment(organization_id=organization_id,
            supplier_account_id=supplier_account_id, payment_no=number,
            payment_date=payment_date, amount_minor=0, currency=supplier.currency,
            method=method, status="posted", created_by=created_by, memo=memo)
        db.add(payment)
        db.flush()
        total = 0
        for allocation in allocations:
            amount = _money(allocation.get("amount_minor"), "Allocation")
            bill = db.scalar(select(SupplierBill).where(
                SupplierBill.id == allocation.get("supplier_bill_id"),
                SupplierBill.organization_id == organization_id,
                SupplierBill.supplier_account_id == supplier_account_id,
                SupplierBill.currency == supplier.currency,
                SupplierBill.status.in_({"posted", "partially_paid"}),
            ).with_for_update())
            if bill is None or amount <= 0:
                raise PayablesRuleError("Each allocation must target a posted open bill of this supplier.")
            paid = _posted_supplier_payments(db, bill.id)
            reserved = _reserved_supplier_payments(db, bill.id)
            credits = _posted_supplier_credits(db, bill.id)
            if paid + reserved + credits + amount > int(bill.total_minor):
                raise PayablesRuleError("Payment allocation exceeds the bill's outstanding balance.")
            db.add(SupplierPaymentAllocation(payment_id=payment.id,
                supplier_bill_id=bill.id, amount_minor=amount))
            total += amount
        if total <= 0:
            raise PayablesRuleError("Payment total must be positive.")
        payment.amount_minor = total
        entry = JournalEntry(organization_id=organization_id,
            entry_no=f"APP-{number}", entry_date=payment_date,
            description=f"Supplier payment {number}", status="draft",
            source_type="supplier_payment", source_id=payment.id, created_by=created_by)
        db.add(entry)
        db.flush()
        db.add(JournalLine(journal_entry_id=entry.id,
            account_id=rule.accounts_payable_account_id, description="Reduce supplier payable",
            debit_minor=total, credit_minor=0, currency=supplier.currency))
        db.add(JournalLine(journal_entry_id=entry.id, account_id=cash_id,
            description="Cash/bank settlement", debit_minor=0, credit_minor=total,
            currency=supplier.currency))
        entry.status = "posted"
        entry.posted_at = datetime.now(timezone.utc)
        payment.accounting_journal_entry_id = entry.id
        db.flush()
        for allocation in allocations:
            bill = db.scalar(select(SupplierBill).where(
                SupplierBill.id == allocation["supplier_bill_id"]).with_for_update())
            paid = _posted_supplier_payments(db, bill.id)
            credits = _posted_supplier_credits(db, bill.id)
            bill.status = "paid" if paid + credits >= int(bill.total_minor) else "partially_paid"
        db.add(AuditEvent(organization_id=organization_id, actor_user_id=created_by,
            event_code="payables.supplier_payment.posted", entity_type="supplier_payment",
            entity_id=payment.id, details={"amount_minor": total, "method": method}))
        return payment.id



def schedule_supplier_check_payment(
    *, organization_id: str, supplier_account_id: str, payment_no: str,
    check_id: str, allocations: list[dict], created_by: str | None = None,
    memo: str | None = None,
) -> str:
    """Reserve supplier bills against a prepared outgoing check until bank clearance."""
    if not allocations:
        raise PayablesRuleError("At least one bill allocation is required.")
    bill_ids = [item.get("supplier_bill_id") for item in allocations]
    if any(not value for value in bill_ids) or len(set(bill_ids)) != len(bill_ids):
        raise PayablesRuleError("Each supplier bill may appear only once.")
    number = (payment_no or "").strip()
    if not number:
        raise PayablesRuleError("Payment number is required.")
    with session_scope() as db:
        supplier = db.scalar(select(SupplierAccount).where(
            SupplierAccount.id == supplier_account_id,
            SupplierAccount.organization_id == organization_id,
            SupplierAccount.is_active.is_(True)))
        check = db.scalar(select(TreasuryCheck).where(
            TreasuryCheck.id == check_id, TreasuryCheck.organization_id == organization_id
        ).with_for_update())
        if supplier is None or check is None:
            raise PayablesRuleError("Supplier or outgoing treasury check was not found.")
        if check.direction != "issued" or check.status != "prepared":
            raise PayablesRuleError("Only a prepared outgoing check can be linked.")
        if check.currency != supplier.currency:
            raise PayablesRuleError("Check and supplier currencies must match.")
        if check.issued_to_person_id and check.issued_to_person_id != supplier.person_id:
            raise PayablesRuleError("Outgoing check beneficiary must match the supplier.")
        if db.scalar(select(SupplierPayment.id).where(SupplierPayment.treasury_check_id == check.id)) or db.scalar(
            select(ThirdPartyPayment.id).where(ThirdPartyPayment.treasury_check_id == check.id)
        ):
            raise PayablesRuleError("This outgoing check is already linked to another payable payment.")
        total, locked_bills = 0, []
        for item in allocations:
            amount = _money(item.get("amount_minor"), "Allocation")
            bill = db.scalar(select(SupplierBill).where(
                SupplierBill.id == item["supplier_bill_id"],
                SupplierBill.organization_id == organization_id,
                SupplierBill.supplier_account_id == supplier_account_id,
                SupplierBill.currency == supplier.currency,
                SupplierBill.status.in_({"posted", "partially_paid"}),
            ).with_for_update())
            if bill is None or amount <= 0:
                raise PayablesRuleError("Allocation must target an open bill of this supplier.")
            paid = _posted_supplier_payments(db, bill.id)
            reserved = _reserved_supplier_payments(db, bill.id)
            credits = _posted_supplier_credits(db, bill.id)
            if paid + reserved + credits + amount > int(bill.total_minor):
                raise PayablesRuleError("Allocation exceeds the bill's unreserved outstanding balance.")
            locked_bills.append((bill, amount))
            total += amount
        if total != int(check.amount_minor):
            raise PayablesRuleError("Allocated bill total must exactly equal the outgoing check amount.")
        payment = SupplierPayment(
            organization_id=organization_id, supplier_account_id=supplier_account_id,
            payment_no=number, payment_date=datetime.now(timezone.utc),
            amount_minor=total, currency=supplier.currency, method="issued_check",
            treasury_check_id=check.id, status="pending_clear",
            created_by=created_by, memo=memo)
        db.add(payment)
        db.flush()
        for bill, amount in locked_bills:
            db.add(SupplierPaymentAllocation(
                payment_id=payment.id, supplier_bill_id=bill.id, amount_minor=amount))
        db.add(AuditEvent(organization_id=organization_id, actor_user_id=created_by,
            event_code="payables.supplier_check_payment.scheduled",
            entity_type="supplier_payment", entity_id=payment.id,
            details={"treasury_check_id": check.id, "amount_minor": total,
                     "status": "pending_clear"}))
        return payment.id


def get_supplier_payables_report(organization_id: str, as_of: datetime | None = None) -> dict:
    now = as_of or datetime.now(timezone.utc)
    with session_scope() as db:
        bills = list(db.scalars(select(SupplierBill).where(
            SupplierBill.organization_id == organization_id,
            SupplierBill.status.in_({"posted", "partially_paid"}))))
        result = {}
        for bill in bills:
            paid = _posted_supplier_payments(db, bill.id)
            credits = _posted_supplier_credits(db, bill.id)
            outstanding = max(0, int(bill.total_minor) - paid - credits)
            if not outstanding:
                continue
            days = max(0, (now.date() - bill.due_date.date()).days)
            bucket = "current" if now.date() <= bill.due_date.date() else (
                "1_30" if days <= 30 else "31_60" if days <= 60 else "61_90" if days <= 90 else "over_90")
            key = f"{bill.supplier_account_id}:{bill.currency}"
            row = result.setdefault(key, {"supplier_account_id": bill.supplier_account_id,
                "currency": bill.currency, "current": 0, "1_30": 0, "31_60": 0,
                "61_90": 0, "over_90": 0, "total_outstanding_minor": 0})
            row[bucket] += outstanding
            row["total_outstanding_minor"] += outstanding
        return {"as_of": now.isoformat(), "suppliers": list(result.values())}

def create_supplier_credit_note(
    *, organization_id: str, supplier_account_id: str, supplier_bill_id: str,
    credit_note_no: str, issued_at: datetime, subtotal_minor: int,
    tax_minor: int = 0, supplier_return_id: str | None = None,
    created_by: str | None = None, memo: str | None = None,
) -> str:
    """Create a draft supplier credit note against the bill's still-open balance."""
    number = (credit_note_no or "").strip()
    subtotal = _money(subtotal_minor, "Credit subtotal")
    tax = _money(tax_minor, "Credit tax")
    if not number or subtotal + tax <= 0:
        raise PayablesRuleError("Credit note number and a positive credit amount are required.")
    with session_scope() as db:
        bill = db.scalar(select(SupplierBill).where(
            SupplierBill.id == supplier_bill_id,
            SupplierBill.organization_id == organization_id,
            SupplierBill.supplier_account_id == supplier_account_id,
        ).with_for_update())
        if bill is None or bill.status not in {"posted", "partially_paid"}:
            raise PayablesRuleError("Credit note must reference an open posted bill of this supplier.")
        if supplier_return_id:
            return_value = _validate_return_bill_link(
                db, bill=bill, supplier_account_id=supplier_account_id,
                return_id=supplier_return_id,
            )
            if subtotal > return_value:
                raise PayablesRuleError("Credit subtotal exceeds the value of goods in the linked physical return.")
        if tax and not db.scalar(select(SupplierAccountingRule.id).where(
            SupplierAccountingRule.organization_id == organization_id,
            SupplierAccountingRule.is_active.is_(True),
            SupplierAccountingRule.tax_receivable_account_id.is_not(None),
        )):
            raise PayablesRuleError("A recoverable-tax account must be configured for tax-bearing credit notes.")
        outstanding = int(bill.total_minor) - _posted_supplier_payments(db, bill.id) - _reserved_supplier_payments(db, bill.id) - _posted_supplier_credits(db, bill.id)
        if subtotal + tax > outstanding:
            raise PayablesRuleError("Credit note exceeds the supplier bill's uncredited outstanding balance.")
        note = SupplierCreditNote(
            organization_id=organization_id, supplier_account_id=supplier_account_id,
            supplier_bill_id=bill.id, supplier_return_id=supplier_return_id,
            credit_note_no=number, issued_at=issued_at,
            currency=bill.currency, subtotal_minor=subtotal, tax_minor=tax,
            total_minor=subtotal + tax, status="draft", created_by=created_by, memo=memo,
        )
        db.add(note)
        db.flush()
        db.add(AuditEvent(organization_id=organization_id, actor_user_id=created_by,
            event_code="payables.supplier_credit_note.created", entity_type="supplier_credit_note",
            entity_id=note.id, details={"supplier_bill_id": bill.id, "total_minor": note.total_minor}))
        return note.id


def post_supplier_credit_note(credit_note_id: str, created_by: str | None = None) -> str:
    """Post Dr AP / Cr purchase expense and recoverable tax, reducing the payable."""
    with session_scope() as db:
        note = db.scalar(select(SupplierCreditNote).where(
            SupplierCreditNote.id == credit_note_id
        ).with_for_update())
        if note is None:
            raise PayablesRuleError("Supplier credit note was not found.")
        if note.accounting_journal_entry_id:
            return note.accounting_journal_entry_id
        if note.status != "draft":
            raise PayablesRuleError("Only a draft supplier credit note can be posted.")
        bill = db.scalar(select(SupplierBill).where(
            SupplierBill.id == note.supplier_bill_id
        ).with_for_update())
        if bill is None or bill.status not in {"posted", "partially_paid"}:
            raise PayablesRuleError("The referenced supplier bill is not open.")
        if note.supplier_return_id:
            return_value = _validate_return_bill_link(
                db, bill=bill, supplier_account_id=note.supplier_account_id,
                return_id=note.supplier_return_id,
            )
            if int(note.subtotal_minor) > return_value:
                raise PayablesRuleError("Credit subtotal exceeds the value of goods in the linked physical return.")
        outstanding = int(bill.total_minor) - _posted_supplier_payments(db, bill.id) - _posted_supplier_credits(db, bill.id)
        if note.total_minor > outstanding:
            raise PayablesRuleError("Credit note now exceeds the uncredited outstanding balance.")
        rule = db.scalar(select(SupplierAccountingRule).where(
            SupplierAccountingRule.organization_id == note.organization_id,
            SupplierAccountingRule.is_active.is_(True)))
        if rule is None or not rule.tax_receivable_account_id and note.tax_minor:
            raise PayablesRuleError("Supplier accounting mappings are incomplete for this credit note.")
        account_ids = {rule.accounts_payable_account_id, rule.purchase_expense_account_id}
        if note.tax_minor:
            account_ids.add(rule.tax_receivable_account_id)
        accounts = {a.id: a for a in db.scalars(select(LedgerAccount).where(
            LedgerAccount.id.in_(account_ids),
            LedgerAccount.organization_id == note.organization_id,
            LedgerAccount.is_active.is_(True)))}
        if set(accounts) != account_ids or any(a.currency != note.currency for a in accounts.values()):
            raise PayablesRuleError("Credit note ledger accounts must be active and match its currency.")
        entry = JournalEntry(
            organization_id=note.organization_id,
            entry_no=f"APCN-{note.id}",
            entry_date=note.issued_at,
            description=f"Supplier credit note {note.credit_note_no}",
            status="draft", source_type="supplier_credit_note",
            source_id=note.id, created_by=created_by,
        )
        db.add(entry)
        db.flush()
        db.add(JournalLine(journal_entry_id=entry.id,
            account_id=rule.accounts_payable_account_id,
            description="Reduce supplier payable", debit_minor=note.total_minor,
            credit_minor=0, currency=note.currency))
        if note.subtotal_minor:
            db.add(JournalLine(journal_entry_id=entry.id,
                account_id=rule.purchase_expense_account_id,
                description="Supplier purchase credit", debit_minor=0,
                credit_minor=note.subtotal_minor, currency=note.currency))
        if note.tax_minor:
            db.add(JournalLine(journal_entry_id=entry.id,
                account_id=rule.tax_receivable_account_id,
                description="Reverse recoverable purchase tax", debit_minor=0,
                credit_minor=note.tax_minor, currency=note.currency))
        entry.status = "posted"
        entry.posted_at = datetime.now(timezone.utc)
        note.status = "posted"
        note.accounting_journal_entry_id = entry.id
        paid = _posted_supplier_payments(db, bill.id)
        credits = _posted_supplier_credits(db, bill.id) + int(note.total_minor)
        bill.status = "paid" if paid + credits >= int(bill.total_minor) else "partially_paid"
        db.add(AuditEvent(organization_id=note.organization_id, actor_user_id=created_by,
            event_code="payables.supplier_credit_note.posted", entity_type="supplier_credit_note",
            entity_id=note.id, details={"supplier_bill_id": bill.id,
                "journal_entry_id": entry.id, "total_minor": note.total_minor}))
        return entry.id

