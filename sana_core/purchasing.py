"""Supplier purchasing and controlled goods-receipt services.

A goods receipt increases physical on-hand quantity but remains on quality hold.
Supplier invoices and payable recognition are intentionally a separate workflow.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from sqlalchemy import func, select

from .db import session_scope
from .models import (
    AuditEvent, InventoryLot, InventoryMovement, Organization, Person,
    PurchaseOrder, PurchaseOrderLine, PurchaseReceipt, PurchaseReceiptLine,
    StockItem, StockLocation, SupplierAccount, PurchaseReceiptLine,
    SupplierReturn, SupplierReturnLine,
)


class PurchasingRuleError(ValueError):
    """A supplier purchasing invariant was violated."""


def _qty(value) -> Decimal:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise PurchasingRuleError("Quantity must be a valid decimal.")
    if not amount.is_finite() or amount <= 0:
        raise PurchasingRuleError("Quantity must be greater than zero.")
    amount = amount.quantize(Decimal("0.001"))
    if amount <= 0:
        raise PurchasingRuleError("Quantity is below the supported precision of 0.001.")
    return amount


def create_supplier_account(
    *, organization_id: str, person_id: str, account_code: str,
    supplier_type: str = "supplier", payment_terms_days: int = 0,
    currency: str = "IRR", memo: str | None = None,
) -> str:
    code = (account_code or "").strip()
    if not code or payment_terms_days < 0:
        raise PurchasingRuleError("Supplier code is required and payment terms cannot be negative.")
    currency = (currency or "").strip().upper()
    if not currency:
        raise PurchasingRuleError("Supplier currency is required.")
    with session_scope() as db:
        person = db.scalar(select(Person).where(Person.id == person_id))
        org = db.scalar(select(Organization).where(
            Organization.id == organization_id, Organization.is_active.is_(True)
        ))
        if person is None or not person.is_active or org is None:
            raise PurchasingRuleError("An active person and organization are required.")
        row = SupplierAccount(
            organization_id=organization_id, person_id=person_id,
            account_code=code, supplier_type=supplier_type.strip() or "supplier",
            payment_terms_days=payment_terms_days, currency=currency, memo=memo,
        )
        db.add(row)
        db.flush()
        db.add(AuditEvent(
            organization_id=organization_id, event_code="purchasing.supplier.created",
            entity_type="supplier_account", entity_id=row.id,
            details={"account_code": code, "supplier_type": row.supplier_type},
        ))
        return row.id


def create_purchase_order(
    *, organization_id: str, supplier_account_id: str, order_no: str,
    lines: list[dict], branch_id: str | None = None,
    order_date: datetime | None = None, expected_at: datetime | None = None,
    currency: str | None = None, notes: str | None = None,
    created_by: str | None = None,
) -> str:
    number = (order_no or "").strip()
    if not number or not lines:
        raise PurchasingRuleError("Purchase order number and at least one line are required.")
    now = order_date or datetime.now(timezone.utc)
    with session_scope() as db:
        supplier = db.scalar(select(SupplierAccount).where(
            SupplierAccount.id == supplier_account_id,
            SupplierAccount.organization_id == organization_id,
            SupplierAccount.is_active.is_(True),
        ).with_for_update())
        if supplier is None:
            raise PurchasingRuleError("Active supplier was not found in this organization.")
        if branch_id:
            from .models import Branch
            branch = db.scalar(select(Branch).where(
                Branch.id == branch_id, Branch.organization_id == organization_id,
                Branch.is_active.is_(True),
            ))
            if branch is None:
                raise PurchasingRuleError("Branch must be active and belong to this organization.")
        order_currency = (currency or supplier.currency).strip().upper()
        if order_currency != supplier.currency:
            raise PurchasingRuleError("Purchase order currency must match the supplier account currency.")
        order = PurchaseOrder(
            organization_id=organization_id, branch_id=branch_id,
            supplier_account_id=supplier_account_id, order_no=number,
            order_date=now, expected_at=expected_at, currency=order_currency,
            status="draft", subtotal_minor=0, notes=notes, created_by=created_by,
        )
        db.add(order)
        db.flush()
        subtotal = 0
        seen = set()
        for item in lines:
            stock_item_id = item.get("stock_item_id")
            quantity = _qty(item.get("quantity"))
            unit_price = item.get("unit_price_minor")
            if stock_item_id in seen:
                raise PurchasingRuleError("A stock item may appear only once per purchase-order draft.")
            seen.add(stock_item_id)
            if not isinstance(unit_price, int) or isinstance(unit_price, bool) or unit_price < 0:
                raise PurchasingRuleError("Unit price must be a non-negative integer minor-unit amount.")
            stock = db.scalar(select(StockItem).where(
                StockItem.id == stock_item_id, StockItem.organization_id == organization_id,
                StockItem.is_active.is_(True),
            ))
            if stock is None:
                raise PurchasingRuleError("Every purchased item must be active and belong to this organization.")
            line_total = int((quantity * unit_price).quantize(Decimal("1")))
            subtotal += line_total
            db.add(PurchaseOrderLine(
                purchase_order_id=order.id, stock_item_id=stock_item_id,
                description=item.get("description"), ordered_quantity=quantity,
                unit_price_minor=unit_price, line_total_minor=line_total,
            ))
        order.subtotal_minor = subtotal
        order.status = "approved"
        db.add(AuditEvent(
            organization_id=organization_id, actor_user_id=created_by,
            event_code="purchasing.order.approved", entity_type="purchase_order",
            entity_id=order.id, details={"order_no": number, "subtotal_minor": subtotal},
        ))
        return order.id


def receive_purchase_order(
    *, purchase_order_id: str, location_id: str, receipt_no: str,
    lines: list[dict], received_at: datetime | None = None,
    actor_user_id: str | None = None, notes: str | None = None,
) -> str:
    """Record one partial/full delivery; all received lots start in inspection_hold."""
    number = (receipt_no or "").strip()
    if not number or not lines:
        raise PurchasingRuleError("Receipt number and at least one received line are required.")
    when = received_at or datetime.now(timezone.utc)
    with session_scope() as db:
        order = db.scalar(select(PurchaseOrder).where(
            PurchaseOrder.id == purchase_order_id
        ).with_for_update())
        if order is None or order.status not in {"approved", "partially_received"}:
            raise PurchasingRuleError("Only an approved or partially received purchase order can receive goods.")
        location = db.scalar(select(StockLocation).where(
            StockLocation.id == location_id,
            StockLocation.organization_id == order.organization_id,
            StockLocation.is_active.is_(True),
        ).with_for_update())
        if location is None:
            raise PurchasingRuleError("Receipt location must be active and belong to the purchase organization.")
        receipt = PurchaseReceipt(
            organization_id=order.organization_id, purchase_order_id=order.id,
            receipt_no=number, received_at=when, status="inspection_pending",
            created_by=actor_user_id, notes=notes,
        )
        db.add(receipt)
        db.flush()
        seen = set()
        for item in lines:
            line_id = item.get("purchase_order_line_id")
            quantity = _qty(item.get("quantity"))
            lot_code = (item.get("lot_code") or "").strip()
            if not lot_code or line_id in seen:
                raise PurchasingRuleError("Each received order line needs a unique entry and a lot/roll code.")
            seen.add(line_id)
            po_line = db.scalar(select(PurchaseOrderLine).where(
                PurchaseOrderLine.id == line_id,
                PurchaseOrderLine.purchase_order_id == order.id,
            ).with_for_update())
            if po_line is None:
                raise PurchasingRuleError("Received line does not belong to this purchase order.")
            prior = db.scalar(select(func.coalesce(func.sum(PurchaseReceiptLine.quantity), 0)).join(
                PurchaseReceipt, PurchaseReceipt.id == PurchaseReceiptLine.receipt_id
            ).where(
                PurchaseReceiptLine.purchase_order_line_id == po_line.id,
                PurchaseReceipt.status != "cancelled",
            )) or Decimal("0")
            if Decimal(str(prior)) + quantity > Decimal(str(po_line.ordered_quantity)):
                raise PurchasingRuleError("Cumulative received quantity cannot exceed the ordered quantity.")
            stock = db.scalar(select(StockItem).where(
                StockItem.id == po_line.stock_item_id,
                StockItem.organization_id == order.organization_id,
                StockItem.is_active.is_(True),
            ))
            if stock is None:
                raise PurchasingRuleError("Purchase-order stock item is no longer active.")
            lot = InventoryLot(
                organization_id=order.organization_id, stock_item_id=stock.id,
                location_id=location_id, lot_code=lot_code,
                color_code=item.get("color_code"), quantity_received=quantity,
                quantity_on_hand=quantity, quantity_reserved=Decimal("0"),
                quality_status="inspection_hold", received_at=when,
                memo=f"Purchase receipt {number}",
            )
            db.add(lot)
            db.flush()
            db.add(InventoryMovement(
                organization_id=order.organization_id, lot_id=lot.id,
                movement_type="purchase_receipt", quantity_delta=quantity,
                to_location_id=location_id, source_type="purchase_receipt",
                source_id=receipt.id, occurred_at=when, actor_user_id=actor_user_id,
                memo=f"Supplier receipt {number}; awaiting quality inspection",
            ))
            db.add(PurchaseReceiptLine(
                receipt_id=receipt.id, purchase_order_line_id=po_line.id,
                stock_item_id=stock.id, inventory_lot_id=lot.id,
                quantity=quantity, accepted_quantity=Decimal("0"),
                rejected_quantity=Decimal("0"), unit_cost_minor=po_line.unit_price_minor,
            ))
        db.flush()
        all_lines = list(db.scalars(select(PurchaseOrderLine).where(
            PurchaseOrderLine.purchase_order_id == order.id
        )))
        fully_received = True
        for po_line in all_lines:
            received = db.scalar(select(func.coalesce(func.sum(PurchaseReceiptLine.quantity), 0)).join(
                PurchaseReceipt, PurchaseReceipt.id == PurchaseReceiptLine.receipt_id
            ).where(
                PurchaseReceiptLine.purchase_order_line_id == po_line.id,
                PurchaseReceipt.status != "cancelled",
            )) or Decimal("0")
            if Decimal(str(received)) < Decimal(str(po_line.ordered_quantity)):
                fully_received = False
                break
        order.status = "received" if fully_received else "partially_received"
        db.add(AuditEvent(
            organization_id=order.organization_id, actor_user_id=actor_user_id,
            event_code="purchasing.goods.received", entity_type="purchase_receipt",
            entity_id=receipt.id,
            details={"receipt_no": number, "purchase_order_id": order.id, "status": receipt.status},
        ))
        return receipt.id



def inspect_purchase_receipt(
    *, receipt_id: str, decisions: list[dict],
    actor_user_id: str | None = None, memo: str | None = None,
) -> dict:
    """Record a whole-lot quality decision for every line on a receipt.

    Each line outcome is accepted, quarantined, or rejected. Partial-lot splits
    are deliberately not inferred: they require separate physical lot identities.
    """
    if not decisions:
        raise PurchasingRuleError("At least one inspection decision is required.")
    normalized = {}
    for item in decisions:
        line_id = item.get("receipt_line_id")
        outcome = (item.get("outcome") or "").strip().lower()
        if not line_id or outcome not in {"accepted", "quarantined", "rejected"}:
            raise PurchasingRuleError("Every decision needs a receipt line and a supported outcome.")
        if line_id in normalized:
            raise PurchasingRuleError("A receipt line may be inspected only once per decision.")
        normalized[line_id] = outcome

    with session_scope() as db:
        receipt = db.scalar(select(PurchaseReceipt).where(
            PurchaseReceipt.id == receipt_id
        ).with_for_update())
        if receipt is None or receipt.status == "cancelled":
            raise PurchasingRuleError("An active goods receipt was not found.")
        if receipt.status != "inspection_pending":
            raise PurchasingRuleError("Only receipts awaiting inspection can be inspected.")
        lines = list(db.scalars(select(PurchaseReceiptLine).where(
            PurchaseReceiptLine.receipt_id == receipt_id
        ).with_for_update()))
        if not lines or set(normalized) != {line.id for line in lines}:
            raise PurchasingRuleError("Provide exactly one inspection decision for every receipt line.")

        result = {"accepted_lines": 0, "quarantined_lines": 0, "rejected_lines": 0}
        for line in lines:
            lot = db.scalar(select(InventoryLot).where(
                InventoryLot.id == line.inventory_lot_id,
                InventoryLot.organization_id == receipt.organization_id,
            ).with_for_update())
            if lot is None or lot.quality_status != "inspection_hold":
                raise PurchasingRuleError("Receipt lot is missing or no longer on inspection hold.")
            if Decimal(str(lot.quantity_reserved)) != 0:
                raise PurchasingRuleError("A lot on inspection hold cannot have reservations.")
            quantity = Decimal(str(line.quantity))
            outcome = normalized[line.id]
            line.accepted_quantity = quantity if outcome == "accepted" else Decimal("0")
            line.rejected_quantity = quantity if outcome == "rejected" else Decimal("0")
            lot.quality_status = {
                "accepted": "available",
                "quarantined": "quarantine",
                "rejected": "rejected",
            }[outcome]
            lot.memo = (lot.memo or "") + f"; quality inspection: {outcome}"
            result[f"{outcome}_lines"] += 1
            db.add(AuditEvent(
                organization_id=receipt.organization_id,
                actor_user_id=actor_user_id,
                event_code=f"purchasing.quality.{outcome}",
                entity_type="inventory_lot",
                entity_id=lot.id,
                details={
                    "receipt_id": receipt.id,
                    "receipt_line_id": line.id,
                    "quantity": str(quantity),
                    "memo": memo,
                },
            ))
        receipt.status = "inspection_completed"
        db.add(AuditEvent(
            organization_id=receipt.organization_id,
            actor_user_id=actor_user_id,
            event_code="purchasing.goods.inspection_completed",
            entity_type="purchase_receipt",
            entity_id=receipt.id,
            details=result,
        ))
        return result

def create_supplier_return(
    *, organization_id: str, supplier_account_id: str, return_no: str,
    lines: list[dict], returned_at: datetime | None = None,
    created_by: str | None = None, memo: str | None = None,
) -> str:
    """Prepare a physical return from traceable supplier-received inventory lots."""
    number = (return_no or "").strip()
    if not number or not lines:
        raise PurchasingRuleError("Supplier return number and at least one line are required.")
    seen = set()
    normalized = []
    with session_scope() as db:
        supplier = db.scalar(select(SupplierAccount).where(
            SupplierAccount.id == supplier_account_id,
            SupplierAccount.organization_id == organization_id,
            SupplierAccount.is_active.is_(True),
        ))
        if supplier is None:
            raise PurchasingRuleError("Active supplier was not found in this organization.")
        for item in lines:
            lot_id = item.get("inventory_lot_id")
            reason = (item.get("reason") or "").strip()
            quantity = _qty(item.get("quantity"))
            if not lot_id or lot_id in seen or not reason:
                raise PurchasingRuleError("Each return line needs a unique lot, quantity and reason.")
            seen.add(lot_id)
            lot = db.scalar(select(InventoryLot).join(
                PurchaseReceiptLine, PurchaseReceiptLine.inventory_lot_id == InventoryLot.id
            ).join(PurchaseReceipt, PurchaseReceipt.id == PurchaseReceiptLine.receipt_id
            ).join(PurchaseOrder, PurchaseOrder.id == PurchaseReceipt.purchase_order_id
            ).where(
                InventoryLot.id == lot_id,
                InventoryLot.organization_id == organization_id,
                PurchaseOrder.supplier_account_id == supplier_account_id,
                PurchaseReceipt.status == "inspection_completed",
            ))
            if lot is None:
                raise PurchasingRuleError("Every returned lot must originate from this supplier's completed quality-inspected receipt.")
            if quantity > Decimal(str(lot.quantity_on_hand)) - Decimal(str(lot.quantity_reserved)):
                raise PurchasingRuleError("Return quantity exceeds unreserved on-hand quantity.")
            normalized.append((lot_id, quantity, reason))
        row = SupplierReturn(
            organization_id=organization_id, supplier_account_id=supplier_account_id,
            return_no=number, returned_at=returned_at or datetime.now(timezone.utc),
            status="draft", created_by=created_by, memo=memo,
        )
        db.add(row)
        db.flush()
        for lot_id, quantity, reason in normalized:
            db.add(SupplierReturnLine(
                supplier_return_id=row.id, inventory_lot_id=lot_id,
                quantity=quantity, reason=reason,
            ))
        db.add(AuditEvent(organization_id=organization_id, actor_user_id=created_by,
            event_code="purchasing.supplier_return.created", entity_type="supplier_return",
            entity_id=row.id, details={"return_no": number, "line_count": len(normalized)}))
        return row.id


def post_supplier_return(return_id: str, actor_user_id: str | None = None) -> None:
    """Post physical return movements; AP credit note is recorded separately."""
    with session_scope() as db:
        row = db.scalar(select(SupplierReturn).where(
            SupplierReturn.id == return_id
        ).with_for_update())
        if row is None:
            raise PurchasingRuleError("Supplier return was not found.")
        if row.status != "draft":
            raise PurchasingRuleError("Only draft supplier returns can be posted.")
        lines = list(db.scalars(select(SupplierReturnLine).where(
            SupplierReturnLine.supplier_return_id == row.id
        ).with_for_update()))
        if not lines:
            raise PurchasingRuleError("Supplier return must contain at least one line.")
        now = datetime.now(timezone.utc)
        for line in lines:
            origin_receipt_id = db.scalar(
                select(PurchaseReceipt.id)
                .join(PurchaseReceiptLine, PurchaseReceiptLine.receipt_id == PurchaseReceipt.id)
                .join(InventoryLot, InventoryLot.id == PurchaseReceiptLine.inventory_lot_id)
                .join(PurchaseOrder, PurchaseOrder.id == PurchaseReceipt.purchase_order_id)
                .where(
                    InventoryLot.id == line.inventory_lot_id,
                    InventoryLot.organization_id == row.organization_id,
                    PurchaseReceipt.status == "inspection_completed",
                    PurchaseOrder.organization_id == row.organization_id,
                    PurchaseOrder.supplier_account_id == row.supplier_account_id,
                )
            )
            lot = db.scalar(select(InventoryLot).where(
                InventoryLot.id == line.inventory_lot_id,
                InventoryLot.organization_id == row.organization_id,
            ).with_for_update())
            amount = Decimal(str(line.quantity))
            if origin_receipt_id is None:
                raise PurchasingRuleError("Every posted return line must still trace to this supplier's completed inspected receipt.")
            if lot is None or amount > Decimal(str(lot.quantity_on_hand)) - Decimal(str(lot.quantity_reserved)):
                raise PurchasingRuleError("Return quantity is no longer available; no return movements were posted.")
            lot.quantity_on_hand = Decimal(str(lot.quantity_on_hand)) - amount
            db.add(InventoryMovement(
                organization_id=row.organization_id, lot_id=lot.id,
                movement_type="supplier_return", quantity_delta=-amount,
                from_location_id=lot.location_id, source_type="supplier_return",
                source_id=row.id, occurred_at=now, actor_user_id=actor_user_id,
                memo=line.reason,
            ))
        row.status = "posted"
        db.add(AuditEvent(organization_id=row.organization_id, actor_user_id=actor_user_id,
            event_code="purchasing.supplier_return.posted", entity_type="supplier_return",
            entity_id=row.id, details={"line_count": len(lines)}))

