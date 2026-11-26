"""Transactional lot/roll inventory services.

Physical stock changes are recorded in an append-only movement ledger. Reservations
reduce availability without reducing on-hand quantity; fulfillment reduces both.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone
from sqlalchemy import select
from .db import session_scope
from .models import (
    AuditEvent, InventoryLot, InventoryMovement, InventoryReservation,
    StockItem, StockLocation,
)


class InventoryRuleError(ValueError):
    """An inventory business invariant was violated."""


def _quantity(value) -> Decimal:
    try:
        quantity = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise InventoryRuleError("Quantity must be a valid decimal number.")
    if not quantity.is_finite() or quantity <= 0:
        raise InventoryRuleError("Quantity must be greater than zero.")
    rounded = quantity.quantize(Decimal("0.001"))\n    if rounded <= 0:\n        raise InventoryRuleError("Quantity is below the supported precision of 0.001.")\n    return rounded


def receive_lot(
    *,
    organization_id: str,
    stock_item_id: str,
    location_id: str,
    lot_code: str,
    quantity,
    color_code: str | None = None,
    actor_user_id: str | None = None,
    source_type: str | None = None,
    source_id: str | None = None,
    memo: str | None = None,
) -> str:
    amount = _quantity(quantity)
    if not lot_code or not lot_code.strip():
        raise InventoryRuleError("Lot or roll code is required.")
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        item = db.scalar(select(StockItem).where(
            StockItem.id == stock_item_id,
            StockItem.organization_id == organization_id,
            StockItem.is_active.is_(True),
        ))
        location = db.scalar(select(StockLocation).where(
            StockLocation.id == location_id,
            StockLocation.organization_id == organization_id,
            StockLocation.is_active.is_(True),
        ))
        if item is None or location is None:
            raise InventoryRuleError("Stock item and location must be active and belong to this organization.")
        lot = InventoryLot(
            organization_id=organization_id,
            stock_item_id=stock_item_id,
            location_id=location_id,
            lot_code=lot_code.strip(),
            color_code=color_code,
            quantity_received=amount,
            quantity_on_hand=amount,
            quantity_reserved=Decimal("0"),
            quality_status="available",
            received_at=now,
            memo=memo,
        )
        db.add(lot)
        db.flush()
        db.add(InventoryMovement(
            organization_id=organization_id,
            lot_id=lot.id,
            movement_type="receipt",
            quantity_delta=amount,
            to_location_id=location_id,
            source_type=source_type,
            source_id=source_id,
            occurred_at=now,
            actor_user_id=actor_user_id,
            memo=memo,
        ))
        db.add(AuditEvent(
            organization_id=organization_id,
            actor_user_id=actor_user_id,
            event_code="inventory.lot.received",
            entity_type="inventory_lot",
            entity_id=lot.id,
            details={"lot_code": lot_code.strip(), "quantity": str(amount), "stock_item_id": stock_item_id},
        ))
        return lot.id


def reserve_lot(
    *,
    lot_id: str,
    organization_id: str,
    quantity,
    reserved_for_type: str,
    reserved_for_id: str,
    created_by: str | None = None,
    expires_at: datetime | None = None,
) -> str:
    amount = _quantity(quantity)
    if not isinstance(reserved_for_type, str) or not reserved_for_type.strip() or not isinstance(reserved_for_id, str) or not reserved_for_id.strip():
        raise InventoryRuleError("Reservation purpose and reference are required.")
    with session_scope() as db:
        lot = db.scalar(select(InventoryLot).where(
            InventoryLot.id == lot_id,
            InventoryLot.organization_id == organization_id,
        ).with_for_update())
        if lot is None:
            raise InventoryRuleError("Inventory lot was not found in this organization.")
        if lot.quality_status != "available":
            raise InventoryRuleError("Only quality-approved available stock can be reserved.")
        available = Decimal(lot.quantity_on_hand) - Decimal(lot.quantity_reserved)
        if amount > available:
            raise InventoryRuleError("Requested quantity exceeds available, unreserved stock.")
        lot.quantity_reserved = Decimal(lot.quantity_reserved) + amount
        reservation = InventoryReservation(
            organization_id=organization_id,
            lot_id=lot_id,
            quantity=amount,
            reserved_for_type=reserved_for_type.strip(),
            reserved_for_id=reserved_for_id.strip(),
            status="active",
            expires_at=expires_at,
            created_by=created_by,
        )
        db.add(reservation)
        db.flush()
        db.add(AuditEvent(
            organization_id=organization_id,
            actor_user_id=created_by,
            event_code="inventory.stock.reserved",
            entity_type="inventory_reservation",
            entity_id=reservation.id,
            details={"lot_id": lot_id, "quantity": str(amount), "for_type": reserved_for_type, "for_id": reserved_for_id},
        ))
        return reservation.id


def release_reservation(*, reservation_id: str, organization_id: str, actor_user_id: str | None = None) -> None:
    with session_scope() as db:
        reservation = db.scalar(select(InventoryReservation).where(
            InventoryReservation.id == reservation_id,
            InventoryReservation.organization_id == organization_id,
        ).with_for_update())
        if reservation is None:
            raise InventoryRuleError("Reservation was not found.")
        if reservation.status != "active":
            raise InventoryRuleError("Only active reservations can be released.")
        lot = db.scalar(select(InventoryLot).where(
            InventoryLot.id == reservation.lot_id
        ).with_for_update())
        if lot is None:
            raise InventoryRuleError("Reserved lot no longer exists.")
        lot.quantity_reserved = Decimal(lot.quantity_reserved) - Decimal(reservation.quantity)
        if lot.quantity_reserved < 0:
            raise InventoryRuleError("Inventory reservation balance is inconsistent.")
        reservation.status = "released"
        db.add(AuditEvent(
            organization_id=organization_id,
            actor_user_id=actor_user_id,
            event_code="inventory.stock.reservation_released",
            entity_type="inventory_reservation",
            entity_id=reservation.id,
            details={"lot_id": lot.id, "quantity": str(reservation.quantity)},
        ))


def fulfill_reservation(
    *,
    reservation_id: str,
    organization_id: str,
    actor_user_id: str | None = None,
    source_type: str | None = None,
    source_id: str | None = None,
    memo: str | None = None,
) -> None:
    """Consume reserved quantity; on-hand and reserved balances fall atomically."""
    with session_scope() as db:
        reservation = db.scalar(select(InventoryReservation).where(
            InventoryReservation.id == reservation_id,
            InventoryReservation.organization_id == organization_id,
        ).with_for_update())
        if reservation is None:
            raise InventoryRuleError("Reservation was not found.")
        if reservation.status != "active":
            raise InventoryRuleError("Only active reservations can be fulfilled.")
        lot = db.scalar(select(InventoryLot).where(
            InventoryLot.id == reservation.lot_id
        ).with_for_update())
        if lot is None:
            raise InventoryRuleError("Reserved lot no longer exists.")
        amount = Decimal(reservation.quantity)
        if Decimal(lot.quantity_reserved) < amount or Decimal(lot.quantity_on_hand) < amount:
            raise InventoryRuleError("Inventory balances are inconsistent; fulfillment was blocked.")
        lot.quantity_reserved = Decimal(lot.quantity_reserved) - amount
        lot.quantity_on_hand = Decimal(lot.quantity_on_hand) - amount
        reservation.status = "fulfilled"
        now = datetime.now(timezone.utc)
        db.add(InventoryMovement(
            organization_id=organization_id,
            lot_id=lot.id,
            movement_type="issue",
            quantity_delta=-amount,
            from_location_id=lot.location_id,
            source_type=source_type or reservation.reserved_for_type,
            source_id=source_id or reservation.reserved_for_id,
            occurred_at=now,
            actor_user_id=actor_user_id,
            memo=memo,
        ))
        db.add(AuditEvent(
            organization_id=organization_id,
            actor_user_id=actor_user_id,
            event_code="inventory.stock.reservation_fulfilled",
            entity_type="inventory_reservation",
            entity_id=reservation.id,
            details={"lot_id": lot.id, "quantity": str(amount)},
        ))
