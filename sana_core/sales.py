"""CRM, customer pricing and inventory-backed sales order services."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from datetime import datetime, timezone
from sqlalchemy import select
from .db import session_scope
from .models import (
    AuditEvent, CustomerAccount, InventoryLot, InventoryReservation,
    PriceList, PriceListItem, SalesOrder, SalesOrderLine,
    SalesOrderLineReservation, StockItem,
)


class SalesRuleError(ValueError):
    """A sales or order business invariant was violated."""


def _qty(value) -> Decimal:
    try:
        result = Decimal(str(value)).quantize(Decimal("0.001"))
    except (InvalidOperation, ValueError, TypeError):
        raise SalesRuleError("Order quantity must be a valid decimal.")
    if not result.is_finite() or result <= 0:
        raise SalesRuleError("Order quantity must be greater than zero.")
    return result


def calculate_line_total(quantity, unit_price_minor: int) -> int:
    qty = _qty(quantity)
    price = int(unit_price_minor)
    if price < 0:
        raise SalesRuleError("Unit price cannot be negative.")
    return int((qty * price).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def resolve_customer_price(
    *,
    organization_id: str,
    customer_account_id: str,
    stock_item_id: str,
    quantity,
    at: datetime | None = None,
) -> tuple[int, str] | None:
    """Return (unit price minor, currency); customer-specific list wins over general list."""
    qty = _qty(quantity)
    now = at or datetime.now(timezone.utc)
    with session_scope() as db:
        account = db.scalar(select(CustomerAccount).where(
            CustomerAccount.id == customer_account_id,
            CustomerAccount.organization_id == organization_id,
            CustomerAccount.is_active.is_(True),
        ))
        if account is None:
            raise SalesRuleError("Active customer account was not found.")
        lists = list(db.scalars(select(PriceList).where(
            PriceList.organization_id == organization_id,
            PriceList.is_active.is_(True),
            ((PriceList.customer_account_id == customer_account_id) | (PriceList.customer_account_id.is_(None))),
            ((PriceList.valid_from.is_(None)) | (PriceList.valid_from <= now)),
            ((PriceList.valid_until.is_(None)) | (PriceList.valid_until >= now)),
        )))
        lists.sort(key=lambda row: row.customer_account_id == customer_account_id, reverse=True)
        for price_list in lists:
            tiers = list(db.scalars(select(PriceListItem).where(
                PriceListItem.price_list_id == price_list.id,
                PriceListItem.stock_item_id == stock_item_id,
                PriceListItem.minimum_quantity <= qty,
            ).order_by(PriceListItem.minimum_quantity.desc())))
            if tiers:
                return int(tiers[0].unit_price_minor), price_list.currency
        return None


def create_sales_order(
    *,
    organization_id: str,
    customer_account_id: str,
    order_no: str,
    branch_id: str | None = None,
    currency: str = "IRR",
    requested_delivery_at: datetime | None = None,
    created_by: str | None = None,
    notes: str | None = None,
) -> str:
    if not order_no or not order_no.strip():
        raise SalesRuleError("Order number is required.")
    with session_scope() as db:
        customer = db.scalar(select(CustomerAccount).where(
            CustomerAccount.id == customer_account_id,
            CustomerAccount.organization_id == organization_id,
            CustomerAccount.is_active.is_(True),
        ))
        if customer is None:
            raise SalesRuleError("Active customer account was not found in this organization.")
        order = SalesOrder(
            organization_id=organization_id,
            branch_id=branch_id,
            customer_account_id=customer_account_id,
            order_no=order_no.strip(),
            order_date=datetime.now(timezone.utc),
            currency=currency,
            status="draft",
            requested_delivery_at=requested_delivery_at,
            created_by=created_by,
            notes=notes,
        )
        db.add(order)
        db.flush()
        db.add(AuditEvent(
            organization_id=organization_id,
            actor_user_id=created_by,
            event_code="sales.order.created",
            entity_type="sales_order",
            entity_id=order.id,
            details={"order_no": order.order_no, "customer_account_id": customer_account_id},
        ))
        return order.id


def add_sales_order_line(
    *,
    order_id: str,
    stock_item_id: str,
    quantity,
    unit_price_minor: int,
    description: str | None = None,
) -> str:
    qty = _qty(quantity)
    price = int(unit_price_minor)
    total = calculate_line_total(qty, price)
    with session_scope() as db:
        order = db.scalar(select(SalesOrder).where(SalesOrder.id == order_id).with_for_update())
        if order is None:
            raise SalesRuleError("Sales order was not found.")
        if order.status != "draft":
            raise SalesRuleError("Only draft orders can be edited.")
        item = db.scalar(select(StockItem).where(
            StockItem.id == stock_item_id,
            StockItem.organization_id == order.organization_id,
            StockItem.is_active.is_(True),
        ))
        if item is None:
            raise SalesRuleError("Active stock item was not found in this organization.")
        line = SalesOrderLine(
            sales_order_id=order_id,
            stock_item_id=stock_item_id,
            description=description,
            quantity=qty,
            unit_price_minor=price,
            line_total_minor=total,
            currency=order.currency,
        )
        db.add(line)
        order.subtotal_minor = int(order.subtotal_minor) + total
        order.total_minor = int(order.subtotal_minor)
        db.flush()
        return line.id


def confirm_sales_order(*, order_id: str, actor_user_id: str | None = None) -> None:
    """Confirm an order only after reserving every line from available physical lots."""
    with session_scope() as db:
        order = db.scalar(select(SalesOrder).where(SalesOrder.id == order_id).with_for_update())
        if order is None:
            raise SalesRuleError("Sales order was not found.")
        if order.status != "draft":
            raise SalesRuleError("Only draft orders can be confirmed.")
        lines = list(db.scalars(select(SalesOrderLine).where(
            SalesOrderLine.sales_order_id == order_id
        ).order_by(SalesOrderLine.id)))
        if not lines:
            raise SalesRuleError("An order must contain at least one line before confirmation.")

        for line in lines:
            remaining = Decimal(line.quantity)
            lots = list(db.scalars(select(InventoryLot).where(
                InventoryLot.organization_id == order.organization_id,
                InventoryLot.stock_item_id == line.stock_item_id,
                InventoryLot.quality_status == "available",
                InventoryLot.quantity_on_hand > InventoryLot.quantity_reserved,
            ).order_by(InventoryLot.received_at, InventoryLot.id).with_for_update()))
            for lot in lots:
                available = Decimal(lot.quantity_on_hand) - Decimal(lot.quantity_reserved)
                if available <= 0:
                    continue
                take = min(remaining, available)
                reservation = InventoryReservation(
                    organization_id=order.organization_id,
                    lot_id=lot.id,
                    quantity=take,
                    reserved_for_type="sales_order_line",
                    reserved_for_id=line.id,
                    status="active",
                    created_by=actor_user_id,
                )
                lot.quantity_reserved = Decimal(lot.quantity_reserved) + take
                db.add(reservation)
                db.flush()
                db.add(SalesOrderLineReservation(
                    sales_order_line_id=line.id,
                    inventory_reservation_id=reservation.id,
                ))
                db.add(AuditEvent(
                    organization_id=order.organization_id,
                    actor_user_id=actor_user_id,
                    event_code="inventory.stock.reserved_for_sales_order",
                    entity_type="inventory_reservation",
                    entity_id=reservation.id,
                    details={"order_id": order.id, "order_line_id": line.id, "lot_id": lot.id, "quantity": str(take)},
                ))
                remaining -= take
                if remaining == 0:
                    break
            if remaining > 0:
                raise SalesRuleError(
                    f"Insufficient available stock for item {line.stock_item_id}; order confirmation was cancelled."
                )

        order.status = "confirmed"
        db.add(AuditEvent(
            organization_id=order.organization_id,
            actor_user_id=actor_user_id,
            event_code="sales.order.confirmed",
            entity_type="sales_order",
            entity_id=order.id,
            details={"order_no": order.order_no, "line_count": len(lines), "total_minor": int(order.total_minor)},
        ))
