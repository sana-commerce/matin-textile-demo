"""Production routing and outsourced-workflow services."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_FLOOR, ROUND_HALF_UP
from datetime import datetime, timezone
from sqlalchemy import func, select
from .db import session_scope
from .models import (
    AuditEvent, InventoryLot, InventoryMovement, ProductionMaterialRequirement,
    ProductionOperation, ProductionOrder, ProductionOutputReceipt, ProductionWasteDisposition, SalesOrder,
    StockItem, StockLocation, InventoryReservation, Person,
    ProductionSubcontractorDispatch, ProductionSubcontractorReturn,
    SupplierBill, SupplierBillLine, SupplierAccountingRule, LedgerAccount,
    JournalEntry, JournalLine, PurchaseReceipt, PurchaseReceiptLine,
    PurchaseOrderLine,
)


class ProductionRuleError(ValueError):
    """A production workflow invariant was violated."""


def _qty(value, *, allow_zero: bool = False) -> Decimal:
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.001"))
    except (InvalidOperation, ValueError, TypeError):
        raise ProductionRuleError("Production quantity must be a valid decimal.")
    if not amount.is_finite() or amount < 0 or (amount == 0 and not allow_zero):
        raise ProductionRuleError("Production quantity must be positive.")
    return amount



def allocate_minor_units(total_minor: int, quantities_by_id: dict[str, object]) -> dict[str, int]:
    """Allocate an integer cost exactly in proportion to positive quantities."""
    total = int(total_minor)
    if total < 0 or not quantities_by_id:
        raise ProductionRuleError("A non-negative cost and at least one output are required.")
    quantities = {key: Decimal(str(value)) for key, value in quantities_by_id.items()}
    if any(not value.is_finite() or value <= 0 for value in quantities.values()):
        raise ProductionRuleError("Every output quantity must be positive and finite.")
    total_quantity = sum(quantities.values(), Decimal("0"))
    shares = {}
    fractions = {}
    allocated = 0
    for key, quantity in quantities.items():
        exact = Decimal(total) * quantity / total_quantity
        base = int(exact.to_integral_value(rounding=ROUND_FLOOR))
        shares[key] = base
        fractions[key] = exact - base
        allocated += base
    remainder = total - allocated
    for key in sorted(quantities, key=lambda item: (-fractions[item], item))[:remainder]:
        shares[key] += 1
    return shares


def validate_operation_quantities(input_quantity, output_quantity, waste_quantity) -> tuple[Decimal, Decimal, Decimal]:
    incoming = _qty(input_quantity)
    output = _qty(output_quantity)
    waste = _qty(waste_quantity, allow_zero=True)
    if output + waste > incoming:
        raise ProductionRuleError("Output plus waste cannot exceed operation input.")
    return incoming, output, waste


def create_production_order(
    *,
    organization_id: str,
    order_no: str,
    output_stock_item_id: str,
    planned_quantity,
    base_unit: str = "meter",
    branch_id: str | None = None,
    sales_order_id: str | None = None,
    due_at: datetime | None = None,
    created_by: str | None = None,
    notes: str | None = None,
) -> str:
    quantity = _qty(planned_quantity)
    if not order_no or not order_no.strip():
        raise ProductionRuleError("Production order number is required.")
    with session_scope() as db:
        item = db.scalar(select(StockItem).where(
            StockItem.id == output_stock_item_id,
            StockItem.organization_id == organization_id,
            StockItem.is_active.is_(True),
        ))
        if item is None:
            raise ProductionRuleError("Output stock item must be active and belong to this organization.")
        if sales_order_id:
            sales_order = db.scalar(select(SalesOrder).where(
                SalesOrder.id == sales_order_id,
                SalesOrder.organization_id == organization_id,
            ))
            if sales_order is None:
                raise ProductionRuleError("Linked sales order was not found in this organization.")
        order = ProductionOrder(
            organization_id=organization_id,
            branch_id=branch_id,
            order_no=order_no.strip(),
            output_stock_item_id=output_stock_item_id,
            sales_order_id=sales_order_id,
            planned_quantity=quantity,
            completed_quantity=Decimal("0"),
            base_unit=base_unit,
            status="draft",
            due_at=due_at,
            notes=notes,
            created_by=created_by,
        )
        db.add(order)
        db.flush()
        db.add(AuditEvent(
            organization_id=organization_id,
            actor_user_id=created_by,
            event_code="production.order.created",
            entity_type="production_order",
            entity_id=order.id,
            details={"order_no": order.order_no, "planned_quantity": str(quantity)},
        ))
        return order.id


def add_production_operation(
    *,
    production_order_id: str,
    sequence_no: int,
    operation_code: str,
    title: str,
    processing_type: str,
    processor_person_id: str | None = None,
    is_outsourced: bool = False,
    notes: str | None = None,
) -> str:
    if sequence_no < 1 or not operation_code.strip() or not title.strip():
        raise ProductionRuleError("Operation sequence, code and title are required.")
    if is_outsourced and not processor_person_id:
        raise ProductionRuleError("An outsourced operation must identify its processor/subcontractor.")
    with session_scope() as db:
        order = db.scalar(select(ProductionOrder).where(
            ProductionOrder.id == production_order_id
        ).with_for_update())
        if order is None:
            raise ProductionRuleError("Production order was not found.")
        if order.status != "draft":
            raise ProductionRuleError("Operations can only be changed while the order is draft.")
        operation = ProductionOperation(
            production_order_id=production_order_id,
            sequence_no=sequence_no,
            operation_code=operation_code.strip(),
            title=title.strip(),
            processing_type=processing_type.strip(),
            processor_person_id=processor_person_id,
            is_outsourced=is_outsourced,
            status="pending",
            notes=notes,
        )
        db.add(operation)
        db.flush()
        return operation.id


def add_material_requirement(
    *,
    production_order_id: str,
    stock_item_id: str,
    required_quantity,
    base_unit: str = "meter",
) -> str:
    quantity = _qty(required_quantity)
    with session_scope() as db:
        order = db.scalar(select(ProductionOrder).where(
            ProductionOrder.id == production_order_id
        ).with_for_update())
        if order is None or order.status != "draft":
            raise ProductionRuleError("Material requirements can only be added to a draft production order.")
        item = db.scalar(select(StockItem).where(
            StockItem.id == stock_item_id,
            StockItem.organization_id == order.organization_id,
            StockItem.is_active.is_(True),
        ))
        if item is None:
            raise ProductionRuleError("Required material must be active and belong to this organization.")
        row = ProductionMaterialRequirement(
            production_order_id=production_order_id,
            stock_item_id=stock_item_id,
            required_quantity=quantity,
            issued_quantity=Decimal("0"),
            base_unit=base_unit,
        )
        db.add(row)
        db.flush()
        return row.id


def release_production_order(*, production_order_id: str, actor_user_id: str | None = None) -> None:
    with session_scope() as db:
        order = db.scalar(select(ProductionOrder).where(
            ProductionOrder.id == production_order_id
        ).with_for_update())
        if order is None:
            raise ProductionRuleError("Production order was not found.")
        if order.status != "draft":
            raise ProductionRuleError("Only draft production orders can be released.")
        operations = list(db.scalars(select(ProductionOperation).where(
            ProductionOperation.production_order_id == production_order_id
        )))
        if not operations:
            raise ProductionRuleError("A production order needs at least one operation.")
        sequences = sorted(op.sequence_no for op in operations)
        if sequences != list(range(1, len(sequences) + 1)):
            raise ProductionRuleError("Operation sequence numbers must be continuous from 1.")
        order.status = "released"
        db.add(AuditEvent(
            organization_id=order.organization_id,
            actor_user_id=actor_user_id,
            event_code="production.order.released",
            entity_type="production_order",
            entity_id=order.id,
            details={"operation_count": len(operations)},
        ))



def reserve_production_materials(
    *, production_order_id: str, actor_user_id: str | None = None,
) -> dict:
    """Reserve FIFO available lots for every material requirement atomically."""
    with session_scope() as db:
        order = db.scalar(select(ProductionOrder).where(
            ProductionOrder.id == production_order_id
        ).with_for_update())
        if order is None or order.status not in {"draft", "released"}:
            raise ProductionRuleError("Materials can only be reserved for a draft or released production order.")
        requirements = list(db.scalars(select(ProductionMaterialRequirement).where(
            ProductionMaterialRequirement.production_order_id == order.id
        ).with_for_update()))
        if not requirements:
            return {"reservations_created": 0, "reserved_by_requirement": {}}
        plan, virtual_reserved = [], {}
        for requirement in requirements:
            active = list(db.scalars(select(InventoryReservation).where(
                InventoryReservation.organization_id == order.organization_id,
                InventoryReservation.reserved_for_type == "production_material_requirement",
                InventoryReservation.reserved_for_id == requirement.id,
                InventoryReservation.status == "active",
            )))
            already_reserved = sum((Decimal(str(row.quantity)) for row in active), Decimal("0"))
            remaining = Decimal(str(requirement.required_quantity)) - Decimal(str(requirement.issued_quantity)) - already_reserved
            if remaining < 0:
                raise ProductionRuleError("Issued and reserved material exceeds the production requirement.")
            if remaining == 0:
                continue
            lots = list(db.scalars(select(InventoryLot).where(
                InventoryLot.organization_id == order.organization_id,
                InventoryLot.stock_item_id == requirement.stock_item_id,
                InventoryLot.quality_status == "available",
            ).order_by(InventoryLot.received_at.asc(), InventoryLot.lot_code.asc()).with_for_update()))
            for lot in lots:
                virtual = virtual_reserved.get(lot.id, Decimal("0"))
                available = Decimal(str(lot.quantity_on_hand)) - Decimal(str(lot.quantity_reserved)) - virtual
                if available <= 0:
                    continue
                take = min(remaining, available)
                if take > 0:
                    plan.append((requirement, lot, take))
                    virtual_reserved[lot.id] = virtual + take
                    remaining -= take
                if remaining == 0:
                    break
            if remaining > 0:
                raise ProductionRuleError(
                    f"Insufficient quality-approved stock to reserve material requirement {requirement.id}."
                )
        reserved_by_requirement = {}
        for requirement, lot, amount in plan:
            lot.quantity_reserved = Decimal(str(lot.quantity_reserved)) + amount
            reservation = InventoryReservation(
                organization_id=order.organization_id, lot_id=lot.id,
                quantity=amount, reserved_for_type="production_material_requirement",
                reserved_for_id=requirement.id, status="active",
                created_by=actor_user_id,
            )
            db.add(reservation)
            reserved_by_requirement[requirement.id] = (
                reserved_by_requirement.get(requirement.id, Decimal("0")) + amount
            )
        db.add(AuditEvent(
            organization_id=order.organization_id, actor_user_id=actor_user_id,
            event_code="production.materials.reserved",
            entity_type="production_order", entity_id=order.id,
            details={"reservation_count": len(plan),
                     "reserved_by_requirement": {key: str(value) for key, value in reserved_by_requirement.items()}},
        ))
        return {
            "reservations_created": len(plan),
            "reserved_by_requirement": {key: str(value) for key, value in reserved_by_requirement.items()},
        }


def issue_production_materials(
    *, production_order_id: str, actor_user_id: str | None = None,
) -> dict:
    """Consume reserved FIFO material lots into production in one atomic posting."""
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        order = db.scalar(select(ProductionOrder).where(
            ProductionOrder.id == production_order_id
        ).with_for_update())
        if order is None or order.status != "released":
            raise ProductionRuleError("Materials can only be issued to a released production order.")
        requirements = list(db.scalars(select(ProductionMaterialRequirement).where(
            ProductionMaterialRequirement.production_order_id == order.id
        ).with_for_update()))
        issued_by_requirement = {}
        issue_plan = []
        for requirement in requirements:
            already_issued = Decimal(str(requirement.issued_quantity))
            remaining = Decimal(str(requirement.required_quantity)) - already_issued
            if remaining <= 0:
                continue
            reservations = list(db.scalars(select(InventoryReservation).where(
                InventoryReservation.organization_id == order.organization_id,
                InventoryReservation.reserved_for_type == "production_material_requirement",
                InventoryReservation.reserved_for_id == requirement.id,
                InventoryReservation.status == "active",
            ).with_for_update()))
            reserved_total = sum((Decimal(str(row.quantity)) for row in reservations), Decimal("0"))
            if reserved_total != remaining:
                raise ProductionRuleError("Every remaining material requirement must be fully reserved before issue.")
            for reservation in reservations:
                lot = db.scalar(select(InventoryLot).where(
                    InventoryLot.id == reservation.lot_id,
                    InventoryLot.organization_id == order.organization_id,
                ).with_for_update())
                amount = Decimal(str(reservation.quantity))
                if lot is None or Decimal(str(lot.quantity_reserved)) < amount or Decimal(str(lot.quantity_on_hand)) < amount:
                    raise ProductionRuleError("Reserved material balance is inconsistent; issue was blocked.")
                issue_plan.append((requirement, reservation, lot, amount))
                issued_by_requirement[requirement.id] = (
                    issued_by_requirement.get(requirement.id, Decimal("0")) + amount
                )
        # Perpetual inventory accounting supports both purchased materials and
        # recovered scrap. Recovered scrap must already have a reviewed WIP
        # transfer; its carrying value is relieved from the dedicated scrap asset.
        material_cost_minor = 0
        material_issue_allocations = []
        credits_by_account = {}
        rule = db.scalar(select(SupplierAccountingRule).where(
            SupplierAccountingRule.organization_id == order.organization_id,
            SupplierAccountingRule.is_active.is_(True),
        ))
        scrap_records = {}
        has_scrap = False
        has_purchased = False
        for requirement, reservation, lot, amount in issue_plan:
            scrap = db.scalar(select(ProductionWasteDisposition).where(
                ProductionWasteDisposition.recovered_lot_id == lot.id,
                ProductionWasteDisposition.organization_id == order.organization_id,
            ).with_for_update())
            if scrap is not None:
                has_scrap = True
                if (scrap.disposition != "recoverable" or not scrap.accounting_journal_entry_id
                        or not scrap.valuation_amount_minor or not scrap.currency):
                    raise ProductionRuleError(
                        "Recovered scrap must be financially valued and transferred from WIP before production reuse."
                    )
                if lot.quality_status != "available":
                    raise ProductionRuleError("Recovered scrap must pass quality inspection before production reuse.")
                scrap_records[lot.id] = scrap
            else:
                has_purchased = True

        accounting_enabled = bool(rule and (
            rule.raw_material_inventory_account_id or rule.recoverable_waste_inventory_account_id
        ))
        if has_scrap and (not accounting_enabled or not rule.recoverable_waste_inventory_account_id):
            raise ProductionRuleError("Configure the recoverable-waste inventory account before reusing valued scrap.")
        if accounting_enabled:
            if not rule.production_wip_account_id:
                raise ProductionRuleError("Inventory-accounted production issues require a production WIP asset account.")
            account_ids = [rule.production_wip_account_id]
            if has_purchased:
                if not rule.raw_material_inventory_account_id:
                    raise ProductionRuleError("Configure the raw-material inventory account for purchased materials.")
                account_ids.append(rule.raw_material_inventory_account_id)
            if has_scrap:
                account_ids.append(rule.recoverable_waste_inventory_account_id)
            accounts = {a.id: a for a in db.scalars(select(LedgerAccount).where(
                LedgerAccount.id.in_(account_ids),
                LedgerAccount.organization_id == order.organization_id,
                LedgerAccount.is_active.is_(True),
            ))}
            wip_account = accounts.get(rule.production_wip_account_id)
            raw_account = accounts.get(rule.raw_material_inventory_account_id) if has_purchased else None
            scrap_account = accounts.get(rule.recoverable_waste_inventory_account_id) if has_scrap else None
            if wip_account is None or wip_account.account_type != "asset":
                raise ProductionRuleError("Production WIP must map to an active asset account.")
            for account in (raw_account, scrap_account):
                if account is not None and (account.account_type != "asset" or account.id == wip_account.id
                                            or account.currency != wip_account.currency):
                    raise ProductionRuleError("Material and WIP inventory accounts must be distinct assets in the same currency.")

            planned_by_po_line = {}
            scrap_issued_by_lot = {}
            for requirement, reservation, lot, amount in issue_plan:
                scrap = scrap_records.get(lot.id)
                if scrap is not None:
                    if scrap.currency != wip_account.currency:
                        raise ProductionRuleError("Recovered scrap valuation currency must match the WIP and scrap inventory accounts.")
                    prior_quantity = Decimal(str(db.scalar(select(
                        func.coalesce(func.sum(-InventoryMovement.quantity_delta), 0)
                    ).where(
                        InventoryMovement.organization_id == order.organization_id,
                        InventoryMovement.lot_id == lot.id,
                        InventoryMovement.movement_type == "production_issue",
                    )) or 0))
                    cumulative_before = int((
                        Decimal(int(scrap.valuation_amount_minor)) * prior_quantity
                        / Decimal(str(scrap.quantity))
                    ).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
                    cumulative_after_quantity = prior_quantity + amount
                    cumulative_after = int((
                        Decimal(int(scrap.valuation_amount_minor)) * cumulative_after_quantity
                        / Decimal(str(scrap.quantity))
                    ).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
                    line_cost = cumulative_after - cumulative_before
                    if line_cost < 0 or cumulative_after > int(scrap.valuation_amount_minor):
                        raise ProductionRuleError("Recovered scrap issue valuation exceeds its remaining carrying value.")
                    credit_account = scrap_account
                    material_issue_allocations.append({
                        "lot_id": lot.id, "waste_disposition_id": scrap.id,
                        "quantity": str(amount), "cost_minor": line_cost,
                        "currency": scrap.currency, "source": "recovered_scrap",
                        "credit_account_id": credit_account.id,
                    })
                else:
                    receipt_line = db.scalar(select(PurchaseReceiptLine).join(
                        PurchaseReceipt, PurchaseReceipt.id == PurchaseReceiptLine.receipt_id
                    ).where(
                        PurchaseReceiptLine.inventory_lot_id == lot.id,
                        PurchaseReceipt.organization_id == order.organization_id,
                        PurchaseReceipt.status == "inspection_completed",
                        PurchaseReceiptLine.accepted_quantity > 0,
                    ))
                    if receipt_line is None:
                        raise ProductionRuleError(
                            "Accounted production issues require material lots from accepted purchase receipts or valued recovered scrap."
                        )
                    po_line = db.get(PurchaseOrderLine, receipt_line.purchase_order_line_id)
                    if po_line is None:
                        raise ProductionRuleError("The material receipt has no valid purchase-order valuation.")
                    from .models import PurchaseOrder
                    purchase_order = db.get(PurchaseOrder, po_line.purchase_order_id)
                    if purchase_order is None or purchase_order.currency != raw_account.currency:
                        raise ProductionRuleError("Material purchase currency must match configured inventory and WIP accounts.")
                    planned_by_po_line[po_line.id] = planned_by_po_line.get(po_line.id, Decimal("0")) + amount
                    base_unit_cost = Decimal(int(receipt_line.unit_cost_minor))
                    landed_unit_cost = Decimal(str(receipt_line.landed_cost_minor_per_unit or 0))
                    effective_unit_cost = base_unit_cost + landed_unit_cost
                    line_cost = int((amount * effective_unit_cost).quantize(
                        Decimal("1"), rounding=ROUND_HALF_UP
                    ))
                    credit_account = raw_account
                    material_issue_allocations.append({
                        "lot_id": lot.id, "receipt_line_id": receipt_line.id,
                        "purchase_order_line_id": po_line.id,
                        "quantity": str(amount), "base_unit_cost_minor": int(base_unit_cost),
                        "landed_cost_minor_per_unit": str(landed_unit_cost),
                        "effective_unit_cost_minor": str(effective_unit_cost),
                        "cost_minor": line_cost, "currency": purchase_order.currency,
                        "source": "purchased_material", "credit_account_id": credit_account.id,
                    })
                material_cost_minor += line_cost
                credits_by_account[credit_account.id] = credits_by_account.get(credit_account.id, 0) + line_cost

            for po_line_id, planned_quantity in planned_by_po_line.items():
                posted_billed = db.scalar(select(func.coalesce(func.sum(SupplierBillLine.quantity), 0))
                    .join(SupplierBill, SupplierBill.id == SupplierBillLine.supplier_bill_id)
                    .where(
                        SupplierBillLine.purchase_order_line_id == po_line_id,
                        SupplierBill.organization_id == order.organization_id,
                        SupplierBill.status.in_({"posted", "partially_paid", "paid"}),
                    )) or 0
                already_issued = db.scalar(select(func.coalesce(func.sum(-InventoryMovement.quantity_delta), 0))
                    .join(InventoryLot, InventoryLot.id == InventoryMovement.lot_id)
                    .join(PurchaseReceiptLine, PurchaseReceiptLine.inventory_lot_id == InventoryLot.id)
                    .where(
                        PurchaseReceiptLine.purchase_order_line_id == po_line_id,
                        InventoryMovement.organization_id == order.organization_id,
                        InventoryMovement.movement_type == "production_issue",
                    )) or 0
                if Decimal(str(already_issued)) + planned_quantity > Decimal(str(posted_billed)):
                    raise ProductionRuleError(
                        "Production material issue exceeds quantities covered by posted supplier invoices."
                    )
            if material_cost_minor:
                prior_entries = int(db.scalar(select(func.count(JournalEntry.id)).where(
                    JournalEntry.organization_id == order.organization_id,
                    JournalEntry.source_type == "production_material_issue",
                    JournalEntry.source_id == order.id,
                )) or 0)
                entry = JournalEntry(
                    organization_id=order.organization_id, branch_id=order.branch_id,
                    entry_no=f"PROD-MAT-{order.id[:8]}-{prior_entries + 1}",
                    entry_date=now,
                    description=f"Materials issued to production {order.order_no}",
                    status="posted", source_type="production_material_issue",
                    source_id=order.id, posted_at=now, created_by=actor_user_id,
                )
                db.add(entry)
                db.flush()
                journal_lines = [JournalLine(
                    journal_entry_id=entry.id, account_id=wip_account.id,
                    description=f"Materials consumed by production {order.order_no}",
                    debit_minor=material_cost_minor, credit_minor=0,
                    currency=wip_account.currency,
                )]
                for account_id, credit_amount in sorted(credits_by_account.items()):
                    if credit_amount:
                        credit_account = accounts[account_id]
                        journal_lines.append(JournalLine(
                            journal_entry_id=entry.id, account_id=credit_account.id,
                            description=f"Inventory issued to production {order.order_no}",
                            debit_minor=0, credit_minor=credit_amount,
                            currency=credit_account.currency,
                        ))
                db.add_all(journal_lines)
                db.add(AuditEvent(
                    organization_id=order.organization_id, actor_user_id=actor_user_id,
                    event_code="production.materials.accounted_issue",
                    entity_type="production_order", entity_id=order.id,
                    details={
                        "journal_entry_id": entry.id,
                        "currency": wip_account.currency,
                        "amount_minor": material_cost_minor,
                        "lot_allocations": material_issue_allocations,
                    },
                ))
        for requirement, reservation, lot, amount in issue_plan:
                receipt_line = db.scalar(select(PurchaseReceiptLine).join(
                    PurchaseReceipt, PurchaseReceipt.id == PurchaseReceiptLine.receipt_id
                ).where(
                    PurchaseReceiptLine.inventory_lot_id == lot.id,
                    PurchaseReceipt.organization_id == order.organization_id,
                    PurchaseReceipt.status == "inspection_completed",
                    PurchaseReceiptLine.accepted_quantity > 0,
                ))
                if receipt_line is None:
                    raise ProductionRuleError(
                        "Accounted production issues require material lots from quality-accepted purchase receipts."
                    )
                po_line = db.get(PurchaseOrderLine, receipt_line.purchase_order_line_id)
                if po_line is None:
                    raise ProductionRuleError("The material receipt has no valid purchase-order valuation.")
                from .models import PurchaseOrder
                purchase_order = db.get(PurchaseOrder, po_line.purchase_order_id)
                if purchase_order is None or purchase_order.currency != raw_account.currency:
                    raise ProductionRuleError("Material purchase currency must match configured raw-material and WIP accounts.")
                planned_by_po_line[po_line.id] = planned_by_po_line.get(po_line.id, Decimal("0")) + amount
                base_unit_cost = Decimal(int(receipt_line.unit_cost_minor))
                landed_unit_cost = Decimal(str(receipt_line.landed_cost_minor_per_unit or 0))
                effective_unit_cost = base_unit_cost + landed_unit_cost
                line_cost = int((amount * effective_unit_cost).quantize(
                    Decimal("1"), rounding=ROUND_HALF_UP
                ))
                material_cost_minor += line_cost
                material_issue_allocations.append({
                    "lot_id": lot.id, "receipt_line_id": receipt_line.id,
                    "purchase_order_line_id": po_line.id,
                    "quantity": str(amount), "base_unit_cost_minor": int(base_unit_cost),
                    "landed_cost_minor_per_unit": str(landed_unit_cost),
                    "effective_unit_cost_minor": str(effective_unit_cost),
                    "cost_minor": line_cost,
                })
            for po_line_id, planned_quantity in planned_by_po_line.items():
                posted_billed = db.scalar(select(func.coalesce(func.sum(SupplierBillLine.quantity), 0))
                    .join(SupplierBill, SupplierBill.id == SupplierBillLine.supplier_bill_id)
                    .where(
                        SupplierBillLine.purchase_order_line_id == po_line_id,
                        SupplierBill.organization_id == order.organization_id,
                        SupplierBill.status.in_({"posted", "partially_paid", "paid"}),
                    )) or 0
                already_issued = db.scalar(select(func.coalesce(func.sum(-InventoryMovement.quantity_delta), 0))
                    .join(InventoryLot, InventoryLot.id == InventoryMovement.lot_id)
                    .join(PurchaseReceiptLine, PurchaseReceiptLine.inventory_lot_id == InventoryLot.id)
                    .where(
                        PurchaseReceiptLine.purchase_order_line_id == po_line_id,
                        InventoryMovement.organization_id == order.organization_id,
                        InventoryMovement.movement_type == "production_issue",
                    )) or 0
                if Decimal(str(already_issued)) + planned_quantity > Decimal(str(posted_billed)):
                    raise ProductionRuleError(
                        "Production material issue exceeds quantities covered by posted supplier invoices."
                    )
            if material_cost_minor:
                prior_entries = int(db.scalar(select(func.count(JournalEntry.id)).where(
                    JournalEntry.organization_id == order.organization_id,
                    JournalEntry.source_type == "production_material_issue",
                    JournalEntry.source_id == order.id,
                )) or 0)
                entry = JournalEntry(
                    organization_id=order.organization_id, branch_id=order.branch_id,
                    entry_no=f"PROD-MAT-{order.id[:8]}-{prior_entries + 1}",
                    entry_date=now,
                    description=f"Raw materials issued to production {order.order_no}",
                    status="posted", source_type="production_material_issue",
                    source_id=order.id, posted_at=now, created_by=actor_user_id,
                )
                db.add(entry)
                db.flush()
                db.add_all([
                    JournalLine(
                        journal_entry_id=entry.id, account_id=wip_account.id,
                        description=f"Materials consumed by production {order.order_no}",
                        debit_minor=material_cost_minor, credit_minor=0,
                        currency=raw_account.currency,
                    ),
                    JournalLine(
                        journal_entry_id=entry.id, account_id=raw_account.id,
                        description=f"Raw-material inventory issued to {order.order_no}",
                        debit_minor=0, credit_minor=material_cost_minor,
                        currency=raw_account.currency,
                    ),
                ])
                db.add(AuditEvent(
                    organization_id=order.organization_id, actor_user_id=actor_user_id,
                    event_code="production.materials.accounted_issue",
                    entity_type="production_order", entity_id=order.id,
                    details={
                        "journal_entry_id": entry.id,
                        "currency": raw_account.currency,
                        "amount_minor": material_cost_minor,
                        "lot_allocations": material_issue_allocations,
                    },
                ))
        for requirement, reservation, lot, amount in issue_plan:
            lot.quantity_reserved = Decimal(str(lot.quantity_reserved)) - amount
            lot.quantity_on_hand = Decimal(str(lot.quantity_on_hand)) - amount
            reservation.status = "fulfilled"
            db.add(InventoryMovement(
                organization_id=order.organization_id, lot_id=lot.id,
                movement_type="production_issue", quantity_delta=-amount,
                from_location_id=lot.location_id,
                source_type="production_material_requirement",
                source_id=requirement.id, occurred_at=now,
                actor_user_id=actor_user_id,
                memo=f"Material issued to production order {order.order_no}",
            ))
        for requirement in requirements:
            amount = issued_by_requirement.get(requirement.id, Decimal("0"))
            if amount:
                requirement.issued_quantity = Decimal(str(requirement.issued_quantity)) + amount
        db.add(AuditEvent(
            organization_id=order.organization_id, actor_user_id=actor_user_id,
            event_code="production.materials.issued",
            entity_type="production_order", entity_id=order.id,
            details={"issued_by_requirement": {key: str(value) for key, value in issued_by_requirement.items()}},
        ))
        return {key: str(value) for key, value in issued_by_requirement.items()}


def start_production_operation(*, operation_id: str, actor_user_id: str | None = None) -> None:
    with session_scope() as db:
        operation = db.scalar(select(ProductionOperation).where(
            ProductionOperation.id == operation_id
        ).with_for_update())
        if operation is None:
            raise ProductionRuleError("Production operation was not found.")
        order = db.scalar(select(ProductionOrder).where(
            ProductionOrder.id == operation.production_order_id
        ).with_for_update())
        if order is None or order.status not in {"released", "in_progress"}:
            raise ProductionRuleError("Production order is not released for work.")
        if operation.status != "pending":
            raise ProductionRuleError("Only pending operations can be started.")
        if operation.sequence_no == 1:
            requirements = list(db.scalars(select(ProductionMaterialRequirement).where(
                ProductionMaterialRequirement.production_order_id == order.id
            )))
            if any(Decimal(str(row.issued_quantity)) < Decimal(str(row.required_quantity))
                   for row in requirements):
                raise ProductionRuleError("All planned materials must be issued before the first operation starts.")
        previous = db.scalar(select(ProductionOperation).where(
            ProductionOperation.production_order_id == order.id,
            ProductionOperation.sequence_no == operation.sequence_no - 1,
        ))
        if operation.sequence_no > 1 and (previous is None or previous.status != "completed"):
            raise ProductionRuleError("Previous production operation must be completed first.")
        operation.status = "in_progress"
        operation.started_at = datetime.now(timezone.utc)
        order.status = "in_progress"
        db.add(AuditEvent(
            organization_id=order.organization_id,
            actor_user_id=actor_user_id,
            event_code="production.operation.started",
            entity_type="production_operation",
            entity_id=operation.id,
            details={"order_id": order.id, "sequence_no": operation.sequence_no, "outsourced": operation.is_outsourced},
        ))


def complete_production_operation(
    *,
    operation_id: str,
    input_quantity,
    output_quantity,
    waste_quantity="0",
    output_location_id: str | None = None,
    output_lot_code: str | None = None,
    input_lot_id: str | None = None,
    actor_user_id: str | None = None,
    notes: str | None = None,
) -> str | None:
    incoming, output, waste = validate_operation_quantities(input_quantity, output_quantity, waste_quantity)
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        operation = db.scalar(select(ProductionOperation).where(
            ProductionOperation.id == operation_id
        ).with_for_update())
        if operation is None or operation.status != "in_progress":
            raise ProductionRuleError("Only an in-progress operation can be completed.")
        order = db.scalar(select(ProductionOrder).where(
            ProductionOrder.id == operation.production_order_id
        ).with_for_update())
        if order is None:
            raise ProductionRuleError("Production order was not found.")
        previous = db.scalar(select(ProductionOperation).where(
            ProductionOperation.production_order_id == order.id,
            ProductionOperation.sequence_no == operation.sequence_no - 1,
        )) if operation.sequence_no > 1 else None
        if operation.is_outsourced:
            open_dispatch = db.scalar(select(ProductionSubcontractorDispatch.id).where(
                ProductionSubcontractorDispatch.operation_id == operation.id,
                ProductionSubcontractorDispatch.status != "reconciled",
            ).limit(1))
            if open_dispatch:
                raise ProductionRuleError("All subcontractor custody must be returned or reconciled before operation completion.")
        available_input = Decimal(previous.output_quantity) if previous else Decimal(order.planned_quantity)
        if incoming > available_input:
            raise ProductionRuleError("Operation input exceeds the quantity available from the previous stage.")
        later = db.scalar(select(ProductionOperation.id).where(
            ProductionOperation.production_order_id == order.id,
            ProductionOperation.sequence_no > operation.sequence_no,
        ).limit(1))
        is_final = later is None

        consumed_lot_ids = []
        if operation.is_outsourced:
            dispatches = list(db.scalars(select(ProductionSubcontractorDispatch).where(
                ProductionSubcontractorDispatch.operation_id == operation.id
            ).with_for_update()))
            returned_rows = []
            for dispatch in dispatches:
                returned_rows.extend(list(db.scalars(select(ProductionSubcontractorReturn).where(
                    ProductionSubcontractorReturn.dispatch_id == dispatch.id,
                    ProductionSubcontractorReturn.returned_lot_id.is_not(None),
                ))))
            returned_total = sum((Decimal(str(row.returned_quantity)) for row in returned_rows), Decimal("0"))
            if returned_total < incoming:
                raise ProductionRuleError("Returned subcontractor output is insufficient for the recorded operation input.")
            remaining_to_consume = incoming
            for return_row in returned_rows:
                if remaining_to_consume <= 0:
                    break
                returned_lot = db.scalar(select(InventoryLot).where(
                    InventoryLot.id == return_row.returned_lot_id
                ).with_for_update())
                if returned_lot is None or returned_lot.quality_status != "work_in_progress":
                    raise ProductionRuleError("Subcontractor return lot is not available as production work-in-progress.")
                take = min(remaining_to_consume, Decimal(str(returned_lot.quantity_on_hand)))
                if take <= 0:
                    continue
                returned_lot.quantity_on_hand = Decimal(str(returned_lot.quantity_on_hand)) - take
                consumed_lot_ids.append((returned_lot.id, take, returned_lot.location_id))
                remaining_to_consume -= take
            if remaining_to_consume > 0:
                raise ProductionRuleError("Returned work-in-progress lots do not contain the recorded input quantity.")
        elif operation.sequence_no > 1:
            if not input_lot_id:
                raise ProductionRuleError("A later internal operation must identify its exact previous-stage input lot.")
            prior_receipt = db.scalar(select(ProductionOutputReceipt).where(
                ProductionOutputReceipt.operation_id == previous.id,
                ProductionOutputReceipt.inventory_lot_id == input_lot_id,
            ))
            input_lot = db.scalar(select(InventoryLot).where(
                InventoryLot.id == input_lot_id,
                InventoryLot.organization_id == order.organization_id,
            ).with_for_update())
            if prior_receipt is None or input_lot is None or input_lot.quality_status != "work_in_progress":
                raise ProductionRuleError("Input lot must be an open work-in-progress lot produced by the immediately preceding operation.")
            available_lot = Decimal(str(input_lot.quantity_on_hand)) - Decimal(str(input_lot.quantity_reserved))
            if incoming > available_lot:
                raise ProductionRuleError("Operation input exceeds the selected work-in-progress lot balance.")
            input_lot.quantity_on_hand = Decimal(str(input_lot.quantity_on_hand)) - incoming
            consumed_lot_ids.append((input_lot.id, incoming, input_lot.location_id))

        for consumed_id, consumed_qty, consumed_location in consumed_lot_ids:
            db.add(InventoryMovement(
                organization_id=order.organization_id, lot_id=consumed_id,
                movement_type="production_wip_issue", quantity_delta=-consumed_qty,
                from_location_id=consumed_location, source_type="production_operation",
                source_id=operation.id, occurred_at=now, actor_user_id=actor_user_id,
                memo=f"Input consumed by {operation.operation_code}",
            ))

        operation.actual_input_quantity = incoming
        operation.output_quantity = output
        operation.waste_quantity = waste
        operation.status = "completed"
        operation.completed_at = now
        if notes:
            operation.notes = notes

        receipt_id = None
        if is_final and (not output_location_id or not output_lot_code or not output_lot_code.strip()):
            raise ProductionRuleError("Final operation requires an output warehouse location and lot code.")
        if output_location_id or output_lot_code:
            if not output_location_id or not output_lot_code or not output_lot_code.strip():
                raise ProductionRuleError("Both output location and lot code are required when recording a stage output.")
            location = db.scalar(select(StockLocation).where(
                StockLocation.id == output_location_id,
                StockLocation.organization_id == order.organization_id,
                StockLocation.is_active.is_(True),
                StockLocation.location_type != "subcontractor",
            ).with_for_update())
            if location is None:
                raise ProductionRuleError("Output location must be an active internal location belonging to this organization.")
            output_quality = "pending_inspection" if is_final else "work_in_progress"
            lot = InventoryLot(
                organization_id=order.organization_id,
                stock_item_id=order.output_stock_item_id,
                location_id=output_location_id,
                lot_code=output_lot_code.strip(),
                quantity_received=output,
                quantity_on_hand=output,
                quantity_reserved=Decimal("0"),
                quality_status=output_quality,
                received_at=now,
                memo=f"{'Final production output' if is_final else 'Production WIP'} for {order.order_no}, operation {operation.operation_code}",
            )
            db.add(lot)
            db.flush()
            db.add(InventoryMovement(
                organization_id=order.organization_id,
                lot_id=lot.id,
                movement_type="production_receipt" if is_final else "production_wip_receipt",
                quantity_delta=output,
                to_location_id=output_location_id,
                source_type="production_operation",
                source_id=operation.id,
                occurred_at=now,
                actor_user_id=actor_user_id,
                memo=notes,
            ))
            receipt = ProductionOutputReceipt(
                production_order_id=order.id,
                operation_id=operation.id,
                inventory_lot_id=lot.id,
                quantity=output,
                received_at=now,
                quality_status=output_quality,
            )
            db.add(receipt)
            db.flush()
            receipt_id = receipt.id
        if is_final:
            order.completed_quantity = output
            order.status = "completed"
        db.add(AuditEvent(
            organization_id=order.organization_id,
            actor_user_id=actor_user_id,
            event_code="production.operation.completed",
            entity_type="production_operation",
            entity_id=operation.id,
            details={"order_id": order.id, "input": str(incoming), "output": str(output), "waste": str(waste), "final": is_final},
        ))
        return receipt_id


def dispatch_outsourced_material(
    *, operation_id: str, source_lot_id: str, subcontractor_location_id: str,
    dispatch_no: str, quantity, service_charge_minor: int = 0,
    currency: str = "IRR", actor_user_id: str | None = None, memo: str | None = None,
) -> str:
    """Move an exact source lot quantity into a named subcontractor custody location."""
    amount = _qty(quantity)
    if not dispatch_no or not dispatch_no.strip() or service_charge_minor < 0:
        raise ProductionRuleError("Dispatch number and a non-negative service charge are required.")
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        operation = db.scalar(select(ProductionOperation).where(
            ProductionOperation.id == operation_id
        ).with_for_update())
        if operation is None or not operation.is_outsourced or operation.status != "in_progress":
            raise ProductionRuleError("Only an in-progress outsourced operation can be dispatched.")
        order = db.scalar(select(ProductionOrder).where(
            ProductionOrder.id == operation.production_order_id
        ).with_for_update())
        person = db.scalar(select(Person).where(
            Person.id == operation.processor_person_id, Person.is_active.is_(True)
        ))
        if order is None or person is None:
            raise ProductionRuleError("The production order and active subcontractor must exist.")
        previous = db.scalar(select(ProductionOperation).where(
            ProductionOperation.production_order_id == order.id,
            ProductionOperation.sequence_no == operation.sequence_no - 1,
        )) if operation.sequence_no > 1 else None
        operation_input_limit = Decimal(str(previous.output_quantity)) if previous else Decimal(str(order.planned_quantity))
        prior_dispatches = list(db.scalars(select(ProductionSubcontractorDispatch).where(
            ProductionSubcontractorDispatch.operation_id == operation.id
        )))
        already_dispatched = sum(
            (Decimal(str(row.dispatched_quantity)) for row in prior_dispatches), Decimal("0")
        )
        if already_dispatched + amount > operation_input_limit:
            raise ProductionRuleError("Total subcontractor dispatches cannot exceed the quantity available to this operation.")
        source = db.scalar(select(InventoryLot).where(
            InventoryLot.id == source_lot_id,
            InventoryLot.organization_id == order.organization_id,
        ).with_for_update())
        custody_location = db.scalar(select(StockLocation).where(
            StockLocation.id == subcontractor_location_id,
            StockLocation.organization_id == order.organization_id,
            StockLocation.location_type == "subcontractor",
            StockLocation.is_active.is_(True),
        ).with_for_update())
        if source is None or custody_location is None:
            raise ProductionRuleError("Source lot or subcontractor custody location is invalid.")
        if operation.sequence_no > 1:
            previous = db.scalar(select(ProductionOperation).where(
                ProductionOperation.production_order_id == order.id,
                ProductionOperation.sequence_no == operation.sequence_no - 1,
            ))
            prior_receipt = db.scalar(select(ProductionOutputReceipt).where(
                ProductionOutputReceipt.operation_id == previous.id if previous else False,
                ProductionOutputReceipt.inventory_lot_id == source.id,
            )) if previous else None
            if prior_receipt is None or source.quality_status != "work_in_progress":
                raise ProductionRuleError("Outsourced input must be a work-in-progress lot produced by the immediately preceding operation.")
        available = Decimal(str(source.quantity_on_hand)) - Decimal(str(source.quantity_reserved))
        if source.quality_status != "available" or amount > available:
            raise ProductionRuleError("Dispatch quantity exceeds unreserved, quality-approved stock.")
        source.quantity_on_hand = Decimal(str(source.quantity_on_hand)) - amount
        custody_lot = InventoryLot(
            organization_id=order.organization_id, stock_item_id=source.stock_item_id,
            location_id=custody_location.id, lot_code=f"SUB-{dispatch_no.strip()}",
            color_code=source.color_code, quantity_received=amount, quantity_on_hand=amount,
            quantity_reserved=Decimal("0"), quality_status="subcontractor_custody",
            received_at=now, memo=f"Custody for {dispatch_no.strip()} from lot {source.lot_code}",
        )
        db.add(custody_lot)
        db.flush()
        dispatch = ProductionSubcontractorDispatch(
            organization_id=order.organization_id, production_order_id=order.id,
            operation_id=operation.id, subcontractor_person_id=person.id,
            source_lot_id=source.id, custody_lot_id=custody_lot.id,
            dispatch_no=dispatch_no.strip(), dispatched_quantity=amount,
            returned_quantity=Decimal("0"), loss_quantity=Decimal("0"),
            service_charge_minor=service_charge_minor, currency=currency,
            status="in_custody", dispatched_at=now, memo=memo,
        )
        db.add(dispatch)
        db.flush()
        db.add_all([
            InventoryMovement(
                organization_id=order.organization_id, lot_id=source.id,
                movement_type="outsourced_dispatch", quantity_delta=-amount,
                from_location_id=source.location_id, source_type="production_subcontractor_dispatch",
                source_id=dispatch.id, occurred_at=now, actor_user_id=actor_user_id, memo=memo,
            ),
            InventoryMovement(
                organization_id=order.organization_id, lot_id=custody_lot.id,
                movement_type="outsourced_custody_receipt", quantity_delta=amount,
                to_location_id=custody_location.id, source_type="production_subcontractor_dispatch",
                source_id=dispatch.id, occurred_at=now, actor_user_id=actor_user_id, memo=memo,
            ),
        ])
        db.add(AuditEvent(
            organization_id=order.organization_id, actor_user_id=actor_user_id,
            event_code="production.subcontractor.dispatched",
            entity_type="production_subcontractor_dispatch", entity_id=dispatch.id,
            details={"operation_id": operation.id, "subcontractor_person_id": person.id,
                     "source_lot_id": source.id, "custody_lot_id": custody_lot.id,
                     "quantity": str(amount), "service_charge_minor": service_charge_minor},
        ))
        return dispatch.id


def receive_outsourced_material(
    *, dispatch_id: str, return_location_id: str, returned_quantity,
    loss_quantity="0", return_lot_code: str | None = None,
    actor_user_id: str | None = None, memo: str | None = None,
) -> str | None:
    """Record a partial/full subcontractor return and separately account for process loss."""
    returned = _qty(returned_quantity, allow_zero=True)
    loss = _qty(loss_quantity, allow_zero=True)
    if returned + loss <= 0:
        raise ProductionRuleError("A return must record returned output or process loss.")
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        dispatch = db.scalar(select(ProductionSubcontractorDispatch).where(
            ProductionSubcontractorDispatch.id == dispatch_id
        ).with_for_update())
        if dispatch is None or dispatch.status == "reconciled":
            raise ProductionRuleError("Open subcontractor dispatch was not found.")
        operation = db.scalar(select(ProductionOperation).where(
            ProductionOperation.id == dispatch.operation_id
        ).with_for_update())
        custody = db.scalar(select(InventoryLot).where(
            InventoryLot.id == dispatch.custody_lot_id
        ).with_for_update())
        location = db.scalar(select(StockLocation).where(
            StockLocation.id == return_location_id,
            StockLocation.organization_id == dispatch.organization_id,
            StockLocation.is_active.is_(True),
            StockLocation.location_type != "subcontractor",
        ).with_for_update())
        if operation is None or operation.processor_person_id != dispatch.subcontractor_person_id:
            raise ProductionRuleError("Dispatch subcontractor does not match the production operation.")
        if custody is None or location is None:
            raise ProductionRuleError("Custody lot or internal return location is invalid.")
        remaining = Decimal(str(custody.quantity_on_hand))
        accounted = returned + loss
        if accounted > remaining:
            raise ProductionRuleError("Returned plus loss quantity exceeds the material still in subcontractor custody.")
        if returned > 0 and (not return_lot_code or not return_lot_code.strip()):
            raise ProductionRuleError("A return lot code is required when material is returned.")
        custody.quantity_on_hand = remaining - accounted
        returned_lot_id = None
        if returned > 0:
            lot = InventoryLot(
                organization_id=dispatch.organization_id, stock_item_id=custody.stock_item_id,
                location_id=location.id, lot_code=return_lot_code.strip(),
                color_code=custody.color_code, quantity_received=returned, quantity_on_hand=returned,
                quantity_reserved=Decimal("0"), quality_status="work_in_progress",
                received_at=now, memo=f"Returned from subcontractor dispatch {dispatch.dispatch_no}",
            )
            db.add(lot)
            db.flush()
            returned_lot_id = lot.id
            db.add(InventoryMovement(
                organization_id=dispatch.organization_id, lot_id=lot.id,
                movement_type="outsourced_return", quantity_delta=returned,
                to_location_id=location.id, source_type="production_subcontractor_dispatch",
                source_id=dispatch.id, occurred_at=now, actor_user_id=actor_user_id, memo=memo,
            ))
        db.add(InventoryMovement(
            organization_id=dispatch.organization_id, lot_id=custody.id,
            movement_type="outsourced_return_or_loss", quantity_delta=-accounted,
            from_location_id=custody.location_id, source_type="production_subcontractor_dispatch",
            source_id=dispatch.id, occurred_at=now, actor_user_id=actor_user_id,
            memo=memo or f"Returned {returned}; loss {loss}",
        ))
        dispatch.returned_quantity = Decimal(str(dispatch.returned_quantity)) + returned
        dispatch.loss_quantity = Decimal(str(dispatch.loss_quantity)) + loss
        dispatch.status = "reconciled" if custody.quantity_on_hand == 0 else "partially_returned"
        if dispatch.status == "reconciled":
            dispatch.reconciled_at = now
        db.add(ProductionSubcontractorReturn(
            dispatch_id=dispatch.id, returned_lot_id=returned_lot_id,
            returned_quantity=returned, loss_quantity=loss, returned_at=now,
            received_by=actor_user_id, memo=memo,
        ))
        db.add(AuditEvent(
            organization_id=dispatch.organization_id, actor_user_id=actor_user_id,
            event_code="production.subcontractor.returned",
            entity_type="production_subcontractor_dispatch", entity_id=dispatch.id,
            details={"returned_quantity": str(returned), "loss_quantity": str(loss),
                     "remaining_in_custody": str(custody.quantity_on_hand),
                     "status": dispatch.status, "returned_lot_id": returned_lot_id},
        ))
        return returned_lot_id


def get_subcontractor_custody_report(*, organization_id: str, subcontractor_person_id: str | None = None) -> list[dict]:
    """Summarize open subcontractor custody by dispatch and physical lot."""
    with session_scope() as db:
        query = select(ProductionSubcontractorDispatch).where(
            ProductionSubcontractorDispatch.organization_id == organization_id,
            ProductionSubcontractorDispatch.status != "reconciled",
        ).order_by(ProductionSubcontractorDispatch.dispatched_at)
        if subcontractor_person_id:
            query = query.where(ProductionSubcontractorDispatch.subcontractor_person_id == subcontractor_person_id)
        rows = list(db.scalars(query))
        result = []
        for row in rows:
            custody = db.get(InventoryLot, row.custody_lot_id)
            result.append({
                "dispatch_id": row.id, "dispatch_no": row.dispatch_no,
                "production_order_id": row.production_order_id, "operation_id": row.operation_id,
                "subcontractor_person_id": row.subcontractor_person_id,
                "source_lot_id": row.source_lot_id, "custody_lot_id": row.custody_lot_id,
                "dispatched_quantity": str(row.dispatched_quantity),
                "returned_quantity": str(row.returned_quantity), "loss_quantity": str(row.loss_quantity),
                "remaining_quantity": str(custody.quantity_on_hand if custody else Decimal("0")),
                "service_charge_minor": row.service_charge_minor, "currency": row.currency,
                "status": row.status,
            })
        return result


def get_production_subcontracting_cost_summary(
    *, organization_id: str, production_order_id: str | None = None,
) -> list[dict]:
    """Report recorded subcontractor charges without treating them as posted payables."""
    with session_scope() as db:
        query = select(ProductionSubcontractorDispatch).where(
            ProductionSubcontractorDispatch.organization_id == organization_id,
        ).order_by(
            ProductionSubcontractorDispatch.production_order_id,
            ProductionSubcontractorDispatch.dispatched_at,
        )
        if production_order_id:
            query = query.where(
                ProductionSubcontractorDispatch.production_order_id == production_order_id
            )
        rows = list(db.scalars(query))
        result = []
        for row in rows:
            custody = db.get(InventoryLot, row.custody_lot_id)
            returned = Decimal(str(row.returned_quantity))
            bill_line = db.scalar(select(SupplierBillLine).where(
                SupplierBillLine.production_subcontractor_dispatch_id == row.id
            ))
            bill = db.get(SupplierBill, bill_line.supplier_bill_id) if bill_line else None
            actual_billed = bill_line.line_total_minor if bill_line and bill and bill.status != "cancelled" else None
            result.append({
                "dispatch_id": row.id,
                "dispatch_no": row.dispatch_no,
                "production_order_id": row.production_order_id,
                "operation_id": row.operation_id,
                "subcontractor_person_id": row.subcontractor_person_id,
                "currency": row.currency,
                "service_charge_minor": row.service_charge_minor,
                "actual_billed_minor": actual_billed,
                "actual_bill_status": bill.status if bill else None,
                "actual_bill_invoice_no": bill.supplier_invoice_no if bill else None,
                "actual_vs_recorded_variance_minor": (
                    actual_billed - row.service_charge_minor if actual_billed is not None else None
                ),
                "returned_quantity": str(returned),
                "loss_quantity": str(row.loss_quantity),
                "remaining_in_custody": str(custody.quantity_on_hand if custody else Decimal("0")),
                "service_charge_minor_per_returned_unit": (
                    str((Decimal(row.service_charge_minor) / returned).quantize(Decimal("0.001")))
                    if returned > 0 else None
                ),
                "status": row.status,
                "accounting_status": ("not_invoiced" if bill is None or bill.status == "cancelled" else ("posted" if bill.status == "posted" else "draft")),
            })
        return result


def get_production_order_subcontracting_cost_summary(
    *, organization_id: str, production_order_id: str | None = None,
) -> list[dict]:
    """Aggregate subcontractor estimates and matched invoices by order and currency."""
    rows = get_production_subcontracting_cost_summary(
        organization_id=organization_id, production_order_id=production_order_id,
    )
    grouped: dict[tuple[str, str], dict] = {}
    for row in rows:
        key = (row["production_order_id"], row["currency"])
        summary = grouped.setdefault(key, {
            "production_order_id": key[0], "currency": key[1],
            "dispatch_count": 0, "recorded_service_charge_minor": 0,
            "actual_invoiced_minor": 0, "posted_invoice_minor": 0,
            "draft_invoice_minor": 0, "invoiced_dispatch_count": 0,
            "unbilled_dispatch_count": 0, "loss_quantity": Decimal("0"),
            "remaining_in_custody": Decimal("0"),
        })
        summary["dispatch_count"] += 1
        summary["recorded_service_charge_minor"] += int(row["service_charge_minor"])
        summary["loss_quantity"] += Decimal(row["loss_quantity"])
        summary["remaining_in_custody"] += Decimal(row["remaining_in_custody"])
        actual = row["actual_billed_minor"]
        if actual is None:
            summary["unbilled_dispatch_count"] += 1
        else:
            summary["invoiced_dispatch_count"] += 1
            summary["actual_invoiced_minor"] += int(actual)
            if row["actual_bill_status"] == "posted":
                summary["posted_invoice_minor"] += int(actual)
            elif row["actual_bill_status"] == "draft":
                summary["draft_invoice_minor"] += int(actual)
    for summary in grouped.values():
        summary["estimate_to_invoice_variance_minor"] = (
            summary["actual_invoiced_minor"] - summary["recorded_service_charge_minor"]
        )
        summary["accounting_note"] = (
            "Posted supplier invoices are recognized in AP; draft invoices are not posted liabilities."
        )
    return sorted(grouped.values(), key=lambda item: (item["production_order_id"], item["currency"]))


def inspect_production_output_receipt(
    *, receipt_id: str, outcome: str,
    actor_user_id: str | None = None, memo: str | None = None,
) -> dict:
    """Release, quarantine or reject a completed production output lot."""
    decision = (outcome or "").strip().lower()
    if decision not in {"accepted", "quarantined", "rejected"}:
        raise ProductionRuleError("Production quality outcome must be accepted, quarantined or rejected.")
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        receipt = db.scalar(select(ProductionOutputReceipt).where(
            ProductionOutputReceipt.id == receipt_id
        ).with_for_update())
        if receipt is None or receipt.quality_status != "pending_inspection":
            raise ProductionRuleError("Only a production output awaiting its first inspection can be inspected.")
        order = db.scalar(select(ProductionOrder).where(
            ProductionOrder.id == receipt.production_order_id
        ).with_for_update())
        lot = db.scalar(select(InventoryLot).where(
            InventoryLot.id == receipt.inventory_lot_id,
            InventoryLot.organization_id == order.organization_id if order else False,
        ).with_for_update())
        if order is None or lot is None or lot.quality_status != "pending_inspection":
            raise ProductionRuleError("Production output lot is missing or no longer pending inspection.")
        if Decimal(str(lot.quantity_reserved)) != 0:
            raise ProductionRuleError("A production output lot pending inspection cannot have reservations.")
        mapped_status = {
            "accepted": "available",
            "quarantined": "quarantine",
            "rejected": "rejected",
        }[decision]
        receipt.quality_status = decision
        receipt.inspected_at = now
        receipt.inspected_by = actor_user_id
        receipt.inspection_memo = memo
        lot.quality_status = mapped_status
        lot.memo = (lot.memo or "") + f"; production quality inspection: {decision}"
        db.add(AuditEvent(
            organization_id=order.organization_id,
            actor_user_id=actor_user_id,
            event_code=f"production.quality.{decision}",
            entity_type="inventory_lot",
            entity_id=lot.id,
            details={
                "production_order_id": order.id,
                "production_output_receipt_id": receipt.id,
                "quantity": str(receipt.quantity),
                "memo": memo,
            },
        ))
        return {
            "receipt_id": receipt.id,
            "production_order_id": order.id,
            "inventory_lot_id": lot.id,
            "quantity": str(receipt.quantity),
            "outcome": decision,
            "inventory_quality_status": mapped_status,
            "inspected_at": now.isoformat(),
        }



def record_production_waste_disposition(
    *, operation_id: str, reference: str, disposition: str, quantity,
    reason: str | None = None, recovered_stock_item_id: str | None = None,
    recovery_location_id: str | None = None, actor_user_id: str | None = None,
) -> dict:
    """Classify measured operation waste as recoverable scrap or nonrecoverable loss.

    Recoverable scrap becomes a separate pending-inspection inventory lot;
    nonrecoverable waste is recorded as a measured loss with no stock increase.
    """
    amount = _qty(quantity)
    ref = (reference or "").strip()
    kind = (disposition or "").strip().lower()
    if not ref or kind not in {"recoverable", "nonrecoverable"}:
        raise ProductionRuleError("A unique reference and recoverable/nonrecoverable disposition are required.")
    if kind == "recoverable" and (not recovered_stock_item_id or not recovery_location_id):
        raise ProductionRuleError("Recoverable scrap requires a scrap stock item and an internal recovery location.")
    if kind == "nonrecoverable" and (recovered_stock_item_id or recovery_location_id):
        raise ProductionRuleError("Nonrecoverable waste cannot create a recovered inventory lot.")
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        operation = db.scalar(select(ProductionOperation).where(
            ProductionOperation.id == operation_id
        ).with_for_update())
        if operation is None or operation.status != "completed":
            raise ProductionRuleError("Waste can only be classified after its production operation is completed.")
        order = db.get(ProductionOrder, operation.production_order_id)
        if order is None:
            raise ProductionRuleError("Production order was not found.")
        if db.scalar(select(ProductionWasteDisposition.id).where(
            ProductionWasteDisposition.organization_id == order.organization_id,
            ProductionWasteDisposition.reference == ref,
        )):
            raise ProductionRuleError("This waste reference has already been recorded.")
        already_classified_value = db.scalar(select(
            func.coalesce(func.sum(ProductionWasteDisposition.quantity), 0)
        ).where(ProductionWasteDisposition.operation_id == operation.id))
        already_classified = Decimal(str(already_classified_value or 0))
        declared_waste = Decimal(str(operation.waste_quantity or 0))
        if already_classified + amount > declared_waste:
            raise ProductionRuleError("Classified waste cannot exceed the operation's measured waste quantity.")
        recovered_lot_id = None
        if kind == "recoverable":
            item = db.scalar(select(StockItem).where(
                StockItem.id == recovered_stock_item_id,
                StockItem.organization_id == order.organization_id,
                StockItem.is_active.is_(True),
            ))
            location = db.scalar(select(StockLocation).where(
                StockLocation.id == recovery_location_id,
                StockLocation.organization_id == order.organization_id,
                StockLocation.is_active.is_(True),
                StockLocation.location_type != "subcontractor",
            ))
            if item is None or location is None:
                raise ProductionRuleError("Recovered scrap item and location must be active and belong to this organization.")
            if item.base_unit != order.base_unit:
                raise ProductionRuleError("Recovered scrap stock item must use the production order's base unit.")
            lot_code = f"SCRAP-{ref}"
            if db.scalar(select(InventoryLot.id).where(
                InventoryLot.organization_id == order.organization_id,
                InventoryLot.lot_code == lot_code,
            )):
                raise ProductionRuleError("A recovered scrap lot with this reference already exists.")
            lot = InventoryLot(
                organization_id=order.organization_id, stock_item_id=item.id,
                location_id=location.id, lot_code=lot_code,
                quantity_received=amount, quantity_on_hand=amount,
                quantity_reserved=Decimal("0"), quality_status="pending_inspection",
                received_at=now,
                memo=f"Recoverable production scrap from {order.order_no}/{operation.operation_code}",
            )
            db.add(lot)
            db.flush()
            recovered_lot_id = lot.id
            db.add(InventoryMovement(
                organization_id=order.organization_id, lot_id=lot.id,
                movement_type="production_scrap_recovery", quantity_delta=amount,
                to_location_id=location.id, source_type="production_waste_disposition",
                source_id=ref, occurred_at=now, actor_user_id=actor_user_id,
                memo=reason,
            ))
        record = ProductionWasteDisposition(
            organization_id=order.organization_id, operation_id=operation.id,
            reference=ref, disposition=kind, quantity=amount,
            recovered_stock_item_id=recovered_stock_item_id if kind == "recoverable" else None,
            recovered_lot_id=recovered_lot_id, reason=reason, created_by=actor_user_id,
        )
        db.add(record)
        db.add(AuditEvent(
            organization_id=order.organization_id, actor_user_id=actor_user_id,
            event_code=f"production.waste.{kind}",
            entity_type="production_operation", entity_id=operation.id,
            details={"reference": ref, "quantity": str(amount),
                     "recovered_lot_id": recovered_lot_id, "reason": reason},
        ))
        db.flush()
        return {"disposition_id": record.id, "reference": ref,
                "disposition": kind, "quantity": str(amount),
                "recovered_lot_id": recovered_lot_id,
                "inventory_quality_status": "pending_inspection" if recovered_lot_id else None}


def inspect_recovered_scrap_lot(
    *, lot_id: str, outcome: str, actor_user_id: str | None = None,
    memo: str | None = None,
) -> dict:
    """Release, quarantine or reject a recovered scrap lot after quality review."""
    if outcome not in {"accepted", "quarantined", "rejected"}:
        raise ProductionRuleError("Scrap inspection outcome must be accepted, quarantined or rejected.")
    quality = {"accepted": "available", "quarantined": "quarantine", "rejected": "rejected"}[outcome]
    with session_scope() as db:
        record = db.scalar(select(ProductionWasteDisposition).where(
            ProductionWasteDisposition.recovered_lot_id == lot_id,
        ))
        if record is None:
            raise ProductionRuleError("The lot is not a recovered production scrap lot.")
        lot = db.scalar(select(InventoryLot).where(
            InventoryLot.id == lot_id,
            InventoryLot.organization_id == record.organization_id,
        ).with_for_update())
        if lot is None or lot.quality_status != "pending_inspection":
            raise ProductionRuleError("Only pending recovered scrap lots can be inspected once.")
        lot.quality_status = quality
        db.add(AuditEvent(
            organization_id=record.organization_id, actor_user_id=actor_user_id,
            event_code=f"production.scrap_quality.{outcome}",
            entity_type="inventory_lot", entity_id=lot.id,
            details={"disposition_id": record.id, "memo": memo},
        ))
        return {"lot_id": lot.id, "outcome": outcome, "inventory_quality_status": quality}


def post_production_waste_accounting(
    *, disposition_id: str, amount_minor: int, currency: str,
    actor_user_id: str | None = None,
) -> dict:
    """Post an explicitly reviewed waste value from WIP to scrap inventory or waste expense.

    The amount is supplied by an authorized costing review; no scrap price is
    inferred from quantity. A disposition can be accounted exactly once.
    """
    from .models import SupplierAccountingRule
    try:
        amount = int(amount_minor)
    except (TypeError, ValueError):
        raise ProductionRuleError("Waste valuation must be a positive integer in minor currency units.")
    currency_code = (currency or "").strip().upper()
    if amount <= 0 or not currency_code or amount != amount_minor:
        raise ProductionRuleError("Waste valuation and currency must be valid and positive.")
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        record = db.scalar(select(ProductionWasteDisposition).where(
            ProductionWasteDisposition.id == disposition_id,
        ).with_for_update())
        if record is None:
            raise ProductionRuleError("Production waste disposition was not found.")
        if record.accounting_journal_entry_id:
            raise ProductionRuleError("This waste disposition has already been accounted.")
        operation = db.get(ProductionOperation, record.operation_id)
        order = db.get(ProductionOrder, operation.production_order_id) if operation else None
        if operation is None or order is None:
            raise ProductionRuleError("Waste disposition production source is unavailable.")
        if record.disposition == "recoverable":
            lot = db.get(InventoryLot, record.recovered_lot_id) if record.recovered_lot_id else None
            if lot is None:
                raise ProductionRuleError("Recoverable waste must have its traceable scrap inventory lot.")
        rule = db.scalar(select(SupplierAccountingRule).where(
            SupplierAccountingRule.organization_id == record.organization_id,
            SupplierAccountingRule.is_active.is_(True),
        ))
        if rule is None or not rule.production_wip_account_id:
            raise ProductionRuleError("Configure the production WIP account before posting waste valuation.")
        debit_account_id = (
            rule.recoverable_waste_inventory_account_id
            if record.disposition == "recoverable"
            else rule.production_waste_expense_account_id
        )
        if not debit_account_id:
            raise ProductionRuleError(
                "Configure the recoverable-waste inventory asset account or nonrecoverable-waste expense account."
            )
        accounts = {a.id: a for a in db.scalars(select(LedgerAccount).where(
            LedgerAccount.id.in_([rule.production_wip_account_id, debit_account_id]),
            LedgerAccount.organization_id == record.organization_id,
            LedgerAccount.is_active.is_(True),
        ))}
        wip = accounts.get(rule.production_wip_account_id)
        debit = accounts.get(debit_account_id)
        expected_type = "asset" if record.disposition == "recoverable" else "expense"
        if (wip is None or debit is None or wip.account_type != "asset"
                or debit.account_type != expected_type or wip.id == debit.id
                or wip.currency != currency_code or debit.currency != currency_code):
            raise ProductionRuleError("Waste and WIP accounts must be distinct active accounts of the correct type and currency.")
        entry = JournalEntry(
            organization_id=record.organization_id, branch_id=order.branch_id,
            entry_no=f"PROD-WASTE-{record.id[:12]}",
            entry_date=now,
            description=f"{'Recoverable scrap capitalization' if record.disposition == 'recoverable' else 'Production waste expense'} for {order.order_no} ({currency_code})",
            status="posted", source_type="production_waste_accounting",
            source_id=record.id, posted_at=now, created_by=actor_user_id,
        )
        db.add(entry)
        db.flush()
        db.add_all([
            JournalLine(
                journal_entry_id=entry.id, account_id=debit.id,
                description="Recoverable production scrap inventory" if record.disposition == "recoverable" else "Nonrecoverable production waste",
                debit_minor=amount, credit_minor=0, currency=currency_code,
            ),
            JournalLine(
                journal_entry_id=entry.id, account_id=wip.id,
                description=f"Transfer production waste value out of WIP {order.order_no}",
                debit_minor=0, credit_minor=amount, currency=currency_code,
            ),
        ])
        record.valuation_amount_minor = amount
        record.currency = currency_code
        record.accounting_journal_entry_id = entry.id
        db.add(AuditEvent(
            organization_id=record.organization_id, actor_user_id=actor_user_id,
            event_code="production.waste.accounted",
            entity_type="production_waste_disposition", entity_id=record.id,
            details={"journal_entry_id": entry.id, "amount_minor": amount,
                     "currency": currency_code, "disposition": record.disposition},
        ))
        return {"disposition_id": record.id, "journal_entry_id": entry.id,
                "amount_minor": amount, "currency": currency_code,
                "debit_account_id": debit.id, "credit_account_id": wip.id}


def get_production_order_actual_cost_report(
    *, organization_id: str, production_order_id: str,
) -> dict:
    """Build an auditable, currency-separated actual-cost view for a production order.

    Material cost is derived from posted physical issue movements and the exact
    purchase-receipt lot cost. Subcontracting actuals include posted supplier
    bill lines only; dispatch estimates and draft bills remain separate.
    Final output lots receive a proportional cost view by accepted output
    quantity. This is a report, not yet a WIP-to-finished-goods journal posting.
    """
    from collections import defaultdict
    from .models import (
        PurchaseReceiptLine, PurchaseReceipt, PurchaseOrderLine, PurchaseOrder,
    )

    with session_scope() as db:
        order = db.scalar(select(ProductionOrder).where(
            ProductionOrder.id == production_order_id,
            ProductionOrder.organization_id == organization_id,
        ))
        if order is None:
            raise ProductionRuleError("Production order was not found in this organization.")

        # Raw material issue movements retain the exact source lot and requirement.
        issue_rows = list(db.scalars(select(InventoryMovement).where(
            InventoryMovement.organization_id == organization_id,
            InventoryMovement.movement_type == "production_issue",
            InventoryMovement.source_type == "production_material_requirement",
            InventoryMovement.source_id.in_(select(ProductionMaterialRequirement.id).where(
                ProductionMaterialRequirement.production_order_id == order.id
            )),
        )))
        costs = defaultdict(lambda: {
            "currency": None, "material_cost_minor": 0,
            "posted_subcontractor_cost_minor": 0,
            "dispatch_estimate_minor": 0, "draft_subcontractor_invoice_minor": 0,
            "material_issue_quantity": Decimal("0"),
            "unpriced_material_quantity": Decimal("0"),
            "waste_quantity": Decimal("0"),
            "final_output_quantity": Decimal("0"),
        })
        material_lot_details = []
        for movement in issue_rows:
            qty = abs(Decimal(str(movement.quantity_delta)))
            receipt_line = db.scalar(select(PurchaseReceiptLine).where(
                PurchaseReceiptLine.inventory_lot_id == movement.lot_id
            ).order_by(PurchaseReceiptLine.id).limit(1))
            if receipt_line is None:
                material_lot_details.append({
                    "lot_id": movement.lot_id, "issued_quantity": str(qty),
                    "unit_cost_minor": None, "currency": None,
                    "cost_status": "missing_source_cost",
                })
                # Unknown currency is deliberately not guessed or combined.
                continue
            receipt = db.get(PurchaseReceipt, receipt_line.receipt_id)
            po_line = db.get(PurchaseOrderLine, receipt_line.purchase_order_line_id)
            purchase_order = db.get(PurchaseOrder, receipt.purchase_order_id) if receipt else None
            if purchase_order is None or po_line is None:
                material_lot_details.append({
                    "lot_id": movement.lot_id, "issued_quantity": str(qty),
                    "unit_cost_minor": None, "currency": None,
                    "cost_status": "broken_purchase_traceability",
                })
                continue
            currency = purchase_order.currency
            line_cost = int((qty * Decimal(str(receipt_line.unit_cost_minor))).quantize(Decimal("1")))
            bucket = costs[currency]
            bucket["currency"] = currency
            bucket["material_cost_minor"] += line_cost
            bucket["material_issue_quantity"] += qty
            material_lot_details.append({
                "lot_id": movement.lot_id, "issued_quantity": str(qty),
                "unit_cost_minor": receipt_line.unit_cost_minor,
                "currency": currency, "extended_cost_minor": line_cost,
                "cost_status": "costed",
            })

        dispatches = list(db.scalars(select(ProductionSubcontractorDispatch).where(
            ProductionSubcontractorDispatch.organization_id == organization_id,
            ProductionSubcontractorDispatch.production_order_id == order.id,
        )))
        dispatch_estimates = defaultdict(int)
        for dispatch in dispatches:
            dispatch_estimates[dispatch.currency] += int(dispatch.service_charge_minor)
            bill_line = db.scalar(select(SupplierBillLine).where(
                SupplierBillLine.production_subcontractor_dispatch_id == dispatch.id
            ))
            bill = db.get(SupplierBill, bill_line.supplier_bill_id) if bill_line else None
            bucket = costs[dispatch.currency]
            bucket["currency"] = dispatch.currency
            if bill_line and bill and bill.status == "posted":
                bucket["posted_subcontractor_cost_minor"] += int(bill_line.line_total_minor)
            elif bill_line and bill and bill.status == "draft":
                bucket["draft_subcontractor_invoice_minor"] += int(bill_line.line_total_minor)
        for currency, estimate in dispatch_estimates.items():
            costs[currency]["currency"] = currency
            costs[currency]["dispatch_estimate_minor"] = estimate

        operations = list(db.scalars(select(ProductionOperation).where(
            ProductionOperation.production_order_id == order.id
        )))
        total_waste = sum((Decimal(str(op.waste_quantity or 0)) for op in operations), Decimal("0"))
        waste_records = list(db.scalars(select(ProductionWasteDisposition).where(
            ProductionWasteDisposition.organization_id == organization_id,
            ProductionWasteDisposition.operation_id.in_([op.id for op in operations] or [""]),
        )))
        recoverable_waste = sum((Decimal(str(row.quantity)) for row in waste_records if row.disposition == "recoverable"), Decimal("0"))
        nonrecoverable_waste = sum((Decimal(str(row.quantity)) for row in waste_records if row.disposition == "nonrecoverable"), Decimal("0"))
        unclassified_waste = total_waste - recoverable_waste - nonrecoverable_waste
        receipts = list(db.scalars(select(ProductionOutputReceipt).where(
            ProductionOutputReceipt.production_order_id == order.id
        ).order_by(ProductionOutputReceipt.received_at, ProductionOutputReceipt.id)))
        final_receipts = []
        nonaccepted_final_receipts = []
        for receipt in receipts:
            operation = next((op for op in operations if op.id == receipt.operation_id), None)
            if operation is None:
                continue
            if any(op.sequence_no > operation.sequence_no for op in operations):
                continue
            if receipt.quality_status == "accepted":
                final_receipts.append(receipt)
            else:
                nonaccepted_final_receipts.append(receipt)
        # Capitalizable output denominator is accepted finished output only.
        # Pending, quarantined and rejected lots are never costed as saleable rolls.
        total_final_output = sum((Decimal(str(r.quantity)) for r in final_receipts), Decimal("0"))
        nonaccepted_output_quantity = sum(
            (Decimal(str(r.quantity)) for r in nonaccepted_final_receipts), Decimal("0")
        )
        for bucket in costs.values():
            bucket["waste_quantity"] = total_waste
            bucket["final_output_quantity"] = total_final_output

        currency_rows = []
        for currency in sorted(costs):
            bucket = costs[currency]
            known_total = bucket["material_cost_minor"] + bucket["posted_subcontractor_cost_minor"]
            unit_cost = (
                (Decimal(known_total) / total_final_output).quantize(Decimal("0.001"))
                if total_final_output > 0 else None
            )
            currency_rows.append({
                **{k: (str(v) if isinstance(v, Decimal) else v) for k, v in bucket.items()},
                "known_actual_cost_minor": known_total,
                "known_actual_cost_per_final_unit_minor": str(unit_cost) if unit_cost is not None else None,
                "cost_completeness": (
                    "incomplete_missing_material_cost" if any(
                        d["cost_status"] != "costed" for d in material_lot_details
                    ) else "actuals_from_posted_bills_and_receipt_costs"
                ),
            })

        # Allocate each currency's known cost in integer minor units. The
        # largest-remainder method prevents per-roll rounding drift and ensures
        # that the sum of roll allocations equals the order-level known cost.
        roll_allocations = {receipt.id: {} for receipt in final_receipts}
        if total_final_output > 0:
            quantity_map = {receipt.id: receipt.quantity for receipt in final_receipts}
            for row in currency_rows:
                shares = allocate_minor_units(
                    int(row["known_actual_cost_minor"]), quantity_map
                )
                for receipt_id, amount in shares.items():
                    roll_allocations[receipt_id][row["currency"]] = amount

        roll_rows = []
        for receipt in final_receipts:
            lot = db.get(InventoryLot, receipt.inventory_lot_id)
            roll_costs = [{
                "currency": row["currency"],
                "allocated_known_actual_cost_minor": (
                    roll_allocations[receipt.id].get(row["currency"], 0)
                    if total_final_output > 0 else None
                ),
            } for row in currency_rows]
            roll_rows.append({
                "receipt_id": receipt.id, "lot_id": receipt.inventory_lot_id,
                "lot_code": lot.lot_code if lot else None,
                "quantity": str(receipt.quantity),
                "quality_status": receipt.quality_status,
                "cost_by_currency": roll_costs,
            })

        return {
            "production_order_id": order.id,
            "order_no": order.order_no,
            "currency_summaries": currency_rows,
            "material_lot_cost_details": material_lot_details,
            "final_rolls": roll_rows,
            "nonaccepted_final_rolls": [{
                "receipt_id": r.id, "lot_id": r.inventory_lot_id,
                "quantity": str(r.quantity), "quality_status": r.quality_status,
            } for r in nonaccepted_final_receipts],
            "nonaccepted_final_output_quantity": str(nonaccepted_output_quantity),
            "waste_quantity_across_operations": str(total_waste),
            "waste_disposition_summary": {
                "recoverable_quantity": str(recoverable_waste),
                "nonrecoverable_quantity": str(nonrecoverable_waste),
                "unclassified_quantity": str(unclassified_waste),
                "record_count": len(waste_records),
            },
            "final_output_quantity": str(total_final_output),
            "accounting_posting_status": "report_only_wip_transfer_not_yet_posted",
        }


def post_production_wip_to_finished_goods(
    *, organization_id: str, production_order_id: str,
    currency: str, actor_user_id: str | None = None,
) -> dict:
    """Capitalize only posted subcontractor costs already debited to production WIP.

    Raw-material costs in the analytical report are deliberately excluded until
    inventory receipt/issue accounting is implemented. The transfer is atomic,
    currency-specific, idempotent, and allocated to accepted final rolls only.
    """
    from collections import defaultdict
    from .models import (
        JournalEntry, JournalLine, LedgerAccount, SupplierAccountingRule,
    )
    from decimal import ROUND_FLOOR

    currency = (currency or "").strip().upper()
    if not currency:
        raise ProductionRuleError("A currency is required for production cost transfer.")
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        order = db.scalar(select(ProductionOrder).where(
            ProductionOrder.id == production_order_id,
            ProductionOrder.organization_id == organization_id,
        ).with_for_update())
        if order is None:
            raise ProductionRuleError("Production order was not found in this organization.")
        source_id = f"{order.id}:{currency}"
        existing = db.scalar(select(JournalEntry).where(
            JournalEntry.organization_id == organization_id,
            JournalEntry.source_type == "production_wip_to_finished_goods",
            JournalEntry.source_id == source_id,
        ))
        if existing is not None:
            raise ProductionRuleError("This production order and currency have already been transferred.")

        rule = db.scalar(select(SupplierAccountingRule).where(
            SupplierAccountingRule.organization_id == organization_id,
            SupplierAccountingRule.is_active.is_(True),
        ))
        if rule is None or not rule.production_wip_account_id or not rule.finished_goods_inventory_account_id:
            raise ProductionRuleError("Configure production WIP and finished-goods asset accounts first.")
        accounts = {a.id: a for a in db.scalars(select(LedgerAccount).where(
            LedgerAccount.id.in_([
                rule.production_wip_account_id,
                rule.finished_goods_inventory_account_id,
            ]),
            LedgerAccount.organization_id == organization_id,
            LedgerAccount.is_active.is_(True),
        ))}
        wip = accounts.get(rule.production_wip_account_id)
        finished = accounts.get(rule.finished_goods_inventory_account_id)
        if (wip is None or finished is None or wip.account_type != "asset"
                or finished.account_type != "asset" or wip.id == finished.id
                or wip.currency != currency or finished.currency != currency):
            raise ProductionRuleError("Mapped WIP and finished-goods accounts must be distinct active assets in the selected currency.")

        # Only WIP debits from posted subcontractor bills are eligible. Draft
        # invoices and the report's estimated/raw-material costs are excluded.
        dispatches = list(db.scalars(select(ProductionSubcontractorDispatch).where(
            ProductionSubcontractorDispatch.organization_id == organization_id,
            ProductionSubcontractorDispatch.production_order_id == order.id,
            ProductionSubcontractorDispatch.currency == currency,
        )))
        eligible_minor = 0
        for dispatch in dispatches:
            bill_line = db.scalar(select(SupplierBillLine).where(
                SupplierBillLine.production_subcontractor_dispatch_id == dispatch.id,
            ))
            if bill_line is None:
                continue
            bill = db.scalar(select(SupplierBill).where(
                SupplierBill.id == bill_line.supplier_bill_id,
                SupplierBill.organization_id == organization_id,
                SupplierBill.currency == currency,
                SupplierBill.status == "posted",
            ))
            if bill is None or not bill.accounting_journal_entry_id:
                continue
            source_entry = db.scalar(select(JournalEntry).where(
                JournalEntry.id == bill.accounting_journal_entry_id,
                JournalEntry.organization_id == organization_id,
                JournalEntry.status == "posted",
            ))
            if source_entry is None:
                raise ProductionRuleError("A posted subcontractor bill is missing its posted accounting journal.")
            wip_debit = int(db.scalar(select(func.coalesce(func.sum(JournalLine.debit_minor), 0)).where(
                JournalLine.journal_entry_id == source_entry.id,
                JournalLine.account_id == wip.id,
                JournalLine.currency == currency,
            )) or 0)
            if wip_debit < int(bill_line.line_total_minor):
                raise ProductionRuleError("Subcontractor bill line is not fully capitalized in the configured WIP account.")
            eligible_minor += int(bill_line.line_total_minor)

        if eligible_minor <= 0:
            raise ProductionRuleError("No posted subcontractor cost is available in WIP for this order and currency.")

        operations = list(db.scalars(select(ProductionOperation).where(
            ProductionOperation.production_order_id == order.id,
        )))
        receipts = list(db.scalars(select(ProductionOutputReceipt).where(
            ProductionOutputReceipt.production_order_id == order.id,
            ProductionOutputReceipt.quality_status == "accepted",
        ).order_by(ProductionOutputReceipt.received_at, ProductionOutputReceipt.id)))
        final_receipts = []
        for receipt in receipts:
            operation = next((op for op in operations if op.id == receipt.operation_id), None)
            if operation and not any(op.sequence_no > operation.sequence_no for op in operations):
                final_receipts.append(receipt)
        total_qty = sum((Decimal(str(r.quantity)) for r in final_receipts), Decimal("0"))
        if total_qty <= 0:
            raise ProductionRuleError("At least one accepted final output roll is required before capitalization.")

        # Largest-remainder allocation guarantees that roll debits sum exactly
        # to the WIP credit, without losing minor currency units to rounding.
        shares = []
        allocated = 0
        for receipt in final_receipts:
            exact = Decimal(eligible_minor) * Decimal(str(receipt.quantity)) / total_qty
            base = int(exact.to_integral_value(rounding=ROUND_FLOOR))
            shares.append({"receipt": receipt, "amount": base, "fraction": exact - base})
            allocated += base
        remainder = eligible_minor - allocated
        for share in sorted(shares, key=lambda x: (-x["fraction"], x["receipt"].id))[:remainder]:
            share["amount"] += 1

        entry = JournalEntry(
            organization_id=organization_id,
            branch_id=order.branch_id,
            entry_no=f"PROD-FG-{order.id[:8]}-{currency}",
            entry_date=now,
            description=f"Production WIP capitalization for {order.order_no} ({currency})",
            status="posted",
            source_type="production_wip_to_finished_goods",
            source_id=source_id,
            posted_at=now,
            created_by=actor_user_id,
        )
        db.add(entry)
        db.flush()
        for share in shares:
            if share["amount"]:
                receipt = share["receipt"]
                lot = db.get(InventoryLot, receipt.inventory_lot_id)
                db.add(JournalLine(
                    journal_entry_id=entry.id,
                    account_id=finished.id,
                    description=f"Finished roll {lot.lot_code if lot else receipt.inventory_lot_id}",
                    debit_minor=share["amount"], credit_minor=0, currency=currency,
                ))
        db.add(JournalLine(
            journal_entry_id=entry.id, account_id=wip.id,
            description=f"Release production WIP for {order.order_no}",
            debit_minor=0, credit_minor=eligible_minor, currency=currency,
        ))
        db.add(AuditEvent(
            organization_id=organization_id, actor_user_id=actor_user_id,
            event_code="production.wip.capitalized",
            entity_type="production_order", entity_id=order.id,
            details={
                "journal_entry_id": entry.id, "currency": currency,
                "amount_minor": eligible_minor,
                "cost_scope": "posted_subcontractor_services_only",
                "excluded_costs": ["raw_materials_not_accounted_to_wip", "internal_labor", "overhead", "waste"],
                "roll_allocations": [
                    {"receipt_id": s["receipt"].id, "lot_id": s["receipt"].inventory_lot_id,
                     "quantity": str(s["receipt"].quantity), "amount_minor": s["amount"]}
                    for s in shares
                ],
            },
        ))
        return {
            "journal_entry_id": entry.id,
            "production_order_id": order.id,
            "currency": currency,
            "capitalized_minor": eligible_minor,
            "cost_scope": "posted_subcontractor_services_only",
            "roll_allocations": [
                {"receipt_id": s["receipt"].id, "lot_id": s["receipt"].inventory_lot_id,
                 "quantity": str(s["receipt"].quantity), "amount_minor": s["amount"]}
                for s in shares
            ],
        }
