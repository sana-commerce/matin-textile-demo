"""Transactional lot/roll inventory services.

Physical stock changes are recorded in an append-only movement ledger. Reservations
reduce availability without reducing on-hand quantity; fulfillment reduces both.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone
from uuid import uuid4
from sqlalchemy import select
from .db import session_scope
from .models import (
    AuditEvent, InventoryLot, InventoryMovement, InventoryReservation,
    StockItem, StockLocation, InventoryTransfer, InventoryTransferLine,
    InventoryTransferReceiptLine, InventoryCount, InventoryCountLine,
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
    rounded = quantity.quantize(Decimal("0.001"))
    if rounded <= 0:
        raise InventoryRuleError("Quantity is below the supported precision of 0.001.")
    return rounded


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
        ).with_for_update())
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



def create_inventory_transfer(
    *, organization_id: str, transfer_no: str,
    source_location_id: str, destination_location_id: str,
    lines: list[dict], created_by: str | None = None, memo: str | None = None,
) -> str:
    """Prepare a warehouse transfer; physical balances change only at dispatch."""
    number = (transfer_no or "").strip()
    if not number or not lines:
        raise InventoryRuleError("Transfer number and at least one lot line are required.")
    if source_location_id == destination_location_id:
        raise InventoryRuleError("Source and destination locations must be different.")
    seen, normalized = set(), []
    with session_scope() as db:
        locations = list(db.scalars(select(StockLocation).where(
            StockLocation.id.in_([source_location_id, destination_location_id]),
            StockLocation.organization_id == organization_id,
            StockLocation.is_active.is_(True),
        )))
        if len({location.id for location in locations}) != 2:
            raise InventoryRuleError("Both transfer locations must be active and belong to this organization.")
        for item in lines:
            lot_id = item.get("lot_id")
            amount = _quantity(item.get("quantity"))
            if not lot_id or lot_id in seen:
                raise InventoryRuleError("Each source lot may appear only once on a transfer.")
            seen.add(lot_id)
            lot = db.scalar(select(InventoryLot).where(
                InventoryLot.id == lot_id,
                InventoryLot.organization_id == organization_id,
                InventoryLot.location_id == source_location_id,
            ).with_for_update())
            if lot is None:
                raise InventoryRuleError("Every transfer lot must currently be in the selected source location.")
            available = Decimal(str(lot.quantity_on_hand)) - Decimal(str(lot.quantity_reserved))
            if amount > available:
                raise InventoryRuleError("Transfer quantity exceeds unreserved on-hand stock.")
            normalized.append((lot.id, amount))
        transfer = InventoryTransfer(
            organization_id=organization_id, transfer_no=number,
            source_location_id=source_location_id,
            destination_location_id=destination_location_id,
            status="draft", created_by=created_by, memo=memo,
        )
        db.add(transfer)
        db.flush()
        for lot_id, amount in normalized:
            db.add(InventoryTransferLine(
                transfer_id=transfer.id, source_lot_id=lot_id,
                quantity=amount, received_quantity=Decimal("0"),
            ))
        db.add(AuditEvent(
            organization_id=organization_id, actor_user_id=created_by,
            event_code="inventory.transfer.created", entity_type="inventory_transfer",
            entity_id=transfer.id,
            details={"transfer_no": number, "line_count": len(normalized)},
        ))
        return transfer.id


def dispatch_inventory_transfer(
    *, transfer_id: str, organization_id: str,
    actor_user_id: str | None = None,
) -> None:
    """Remove dispatched stock from source on-hand and mark it in transit."""
    with session_scope() as db:
        transfer = db.scalar(select(InventoryTransfer).where(
            InventoryTransfer.id == transfer_id,
            InventoryTransfer.organization_id == organization_id,
        ).with_for_update())
        if transfer is None:
            raise InventoryRuleError("Inventory transfer was not found.")
        if transfer.status != "draft":
            raise InventoryRuleError("Only a draft transfer can be dispatched.")
        lines = list(db.scalars(select(InventoryTransferLine).where(
            InventoryTransferLine.transfer_id == transfer.id
        ).with_for_update()))
        if not lines:
            raise InventoryRuleError("Transfer has no stock lines.")
        now = datetime.now(timezone.utc)
        locked = []
        for line in lines:
            lot = db.scalar(select(InventoryLot).where(
                InventoryLot.id == line.source_lot_id,
                InventoryLot.organization_id == organization_id,
                InventoryLot.location_id == transfer.source_location_id,
            ).with_for_update())
            amount = Decimal(str(line.quantity))
            if lot is None or amount > Decimal(str(lot.quantity_on_hand)) - Decimal(str(lot.quantity_reserved)):
                raise InventoryRuleError("Stock availability changed; transfer dispatch was blocked.")
            locked.append((line, lot, amount))
        for line, lot, amount in locked:
            lot.quantity_on_hand = Decimal(str(lot.quantity_on_hand)) - amount
            db.add(InventoryMovement(
                organization_id=organization_id, lot_id=lot.id,
                movement_type="transfer_dispatch", quantity_delta=-amount,
                from_location_id=transfer.source_location_id,
                source_type="inventory_transfer", source_id=transfer.id,
                occurred_at=now, actor_user_id=actor_user_id,
                memo=f"Transfer {transfer.transfer_no} dispatched; in transit",
            ))
        transfer.status = "dispatched"
        transfer.dispatched_at = now
        db.add(AuditEvent(
            organization_id=organization_id, actor_user_id=actor_user_id,
            event_code="inventory.transfer.dispatched",
            entity_type="inventory_transfer", entity_id=transfer.id,
            details={"line_count": len(lines), "status": "dispatched"},
        ))


def receive_inventory_transfer(
    *, transfer_id: str, organization_id: str, lines: list[dict],
    actor_user_id: str | None = None, received_at: datetime | None = None,
) -> dict:
    """Receive all or part of an in-transit transfer into new traceable lots."""
    if not lines:
        raise InventoryRuleError("At least one transfer line must be received.")
    seen, normalized = set(), []
    with session_scope() as db:
        transfer = db.scalar(select(InventoryTransfer).where(
            InventoryTransfer.id == transfer_id,
            InventoryTransfer.organization_id == organization_id,
        ).with_for_update())
        if transfer is None or transfer.status not in {"dispatched", "partially_received"}:
            raise InventoryRuleError("Only dispatched or partially received transfers can be received.")
        destination = db.scalar(select(StockLocation).where(
            StockLocation.id == transfer.destination_location_id,
            StockLocation.organization_id == organization_id,
            StockLocation.is_active.is_(True),
        ).with_for_update())
        if destination is None:
            raise InventoryRuleError("Transfer destination is no longer active.")
        for item in lines:
            line_id = item.get("transfer_line_id")
            amount = _quantity(item.get("quantity"))
            if not line_id or line_id in seen:
                raise InventoryRuleError("Each transfer line may appear only once in one receipt.")
            seen.add(line_id)
            line = db.scalar(select(InventoryTransferLine).where(
                InventoryTransferLine.id == line_id,
                InventoryTransferLine.transfer_id == transfer.id,
            ).with_for_update())
            if line is None:
                raise InventoryRuleError("Receipt line does not belong to this transfer.")
            remaining = Decimal(str(line.quantity)) - Decimal(str(line.received_quantity))
            if amount > remaining:
                raise InventoryRuleError("Received quantity exceeds the remaining in-transit quantity.")
            source_lot = db.scalar(select(InventoryLot).where(
                InventoryLot.id == line.source_lot_id,
                InventoryLot.organization_id == organization_id,
            ))
            if source_lot is None:
                raise InventoryRuleError("Original source lot is missing.")
            normalized.append((line, source_lot, amount))
        when = received_at or datetime.now(timezone.utc)
        received_total = Decimal("0")
        for line, source_lot, amount in normalized:
            destination_lot = InventoryLot(
                organization_id=organization_id, stock_item_id=source_lot.stock_item_id,
                location_id=transfer.destination_location_id,
                lot_code=f"{source_lot.lot_code[:80]}-T{uuid4().hex[:12]}",
                color_code=source_lot.color_code,
                quantity_received=amount, quantity_on_hand=amount,
                quantity_reserved=Decimal("0"),
                quality_status=source_lot.quality_status,
                received_at=when,
                memo=f"Received from transfer {transfer.transfer_no}; source lot {source_lot.lot_code}",
            )
            db.add(destination_lot)
            db.flush()
            db.add(InventoryTransferReceiptLine(
                transfer_line_id=line.id, destination_lot_id=destination_lot.id,
                quantity=amount, received_at=when,
            ))
            db.add(InventoryMovement(
                organization_id=organization_id, lot_id=destination_lot.id,
                movement_type="transfer_receive", quantity_delta=amount,
                to_location_id=transfer.destination_location_id,
                source_type="inventory_transfer", source_id=transfer.id,
                occurred_at=when, actor_user_id=actor_user_id,
                memo=f"Transfer {transfer.transfer_no} received from {source_lot.lot_code}",
            ))
            line.received_quantity = Decimal(str(line.received_quantity)) + amount
            received_total += amount
        all_lines = list(db.scalars(select(InventoryTransferLine).where(
            InventoryTransferLine.transfer_id == transfer.id
        )))
        transfer.status = (
            "received" if all(
                Decimal(str(line.received_quantity)) == Decimal(str(line.quantity))
                for line in all_lines
            ) else "partially_received"
        )
        db.add(AuditEvent(
            organization_id=organization_id, actor_user_id=actor_user_id,
            event_code="inventory.transfer.received",
            entity_type="inventory_transfer", entity_id=transfer.id,
            details={"received_quantity": str(received_total), "status": transfer.status},
        ))
        return {"received_quantity": str(received_total), "status": transfer.status}


def cancel_inventory_transfer(
    *, transfer_id: str, organization_id: str, actor_user_id: str | None = None,
) -> None:
    """Cancel a draft transfer without changing stock balances."""
    with session_scope() as db:
        transfer = db.scalar(select(InventoryTransfer).where(
            InventoryTransfer.id == transfer_id,
            InventoryTransfer.organization_id == organization_id,
        ).with_for_update())
        if transfer is None:
            raise InventoryRuleError("Inventory transfer was not found.")
        if transfer.status != "draft":
            raise InventoryRuleError("Only a draft transfer can be cancelled.")
        transfer.status = "cancelled"
        db.add(AuditEvent(
            organization_id=organization_id, actor_user_id=actor_user_id,
            event_code="inventory.transfer.cancelled",
            entity_type="inventory_transfer", entity_id=transfer.id,
            details={"transfer_no": transfer.transfer_no},
        ))




def get_inventory_balance_report(
    organization_id: str, *, location_id: str | None = None,
    stock_item_id: str | None = None,
) -> dict:
    """Return lot-level physical, reserved, available and in-transit balances."""
    with session_scope() as db:
        if location_id and db.scalar(select(StockLocation.id).where(
            StockLocation.id == location_id,
            StockLocation.organization_id == organization_id,
        )) is None:
            raise InventoryRuleError("Report location does not belong to this organization.")
        if stock_item_id and db.scalar(select(StockItem.id).where(
            StockItem.id == stock_item_id,
            StockItem.organization_id == organization_id,
        )) is None:
            raise InventoryRuleError("Report stock item does not belong to this organization.")
        query = select(InventoryLot, StockItem, StockLocation).join(
            StockItem, StockItem.id == InventoryLot.stock_item_id
        ).join(
            StockLocation, StockLocation.id == InventoryLot.location_id
        ).where(InventoryLot.organization_id == organization_id)
        if location_id:
            query = query.where(InventoryLot.location_id == location_id)
        if stock_item_id:
            query = query.where(InventoryLot.stock_item_id == stock_item_id)
        rows = list(db.execute(query.order_by(StockLocation.code, StockItem.sku, InventoryLot.lot_code)))
        balances, location_totals = [], {}
        total_on_hand = Decimal("0")
        total_reserved = Decimal("0")
        total_available = Decimal("0")
        for lot, item, location in rows:
            on_hand = Decimal(str(lot.quantity_on_hand))
            reserved = Decimal(str(lot.quantity_reserved))
            available = max(Decimal("0"), on_hand - reserved) if lot.quality_status == "available" else Decimal("0")
            balances.append({
                "lot_id": lot.id, "sku": item.sku, "item_title": item.title,
                "lot_code": lot.lot_code, "color_code": lot.color_code,
                "location_id": location.id, "location_code": location.code,
                "location_name": location.name, "quality_status": lot.quality_status,
                "on_hand": str(on_hand), "reserved": str(reserved),
                "available": str(available),
            })
            summary = location_totals.setdefault(location.id, {
                "location_id": location.id, "location_code": location.code,
                "location_name": location.name, "on_hand": Decimal("0"),
                "reserved": Decimal("0"), "available": Decimal("0"),
            })
            summary["on_hand"] += on_hand
            summary["reserved"] += reserved
            summary["available"] += available
            total_on_hand += on_hand
            total_reserved += reserved
            total_available += available

        transit_query = select(
            InventoryTransfer, InventoryTransferLine, InventoryLot
        ).join(
            InventoryTransferLine, InventoryTransferLine.transfer_id == InventoryTransfer.id
        ).join(
            InventoryLot, InventoryLot.id == InventoryTransferLine.source_lot_id
        ).where(
            InventoryTransfer.organization_id == organization_id,
            InventoryTransfer.status.in_({"dispatched", "partially_received"}),
        )
        if stock_item_id:
            transit_query = transit_query.where(InventoryLot.stock_item_id == stock_item_id)
        transit_rows = list(db.execute(transit_query))
        in_transit, transit_total = [], Decimal("0")
        for transfer, line, source_lot in transit_rows:
            remaining = Decimal(str(line.quantity)) - Decimal(str(line.received_quantity))
            if remaining <= 0:
                continue
            if location_id and location_id not in {
                transfer.source_location_id, transfer.destination_location_id
            }:
                continue
            source = db.get(StockLocation, transfer.source_location_id)
            destination = db.get(StockLocation, transfer.destination_location_id)
            item = db.get(StockItem, source_lot.stock_item_id)
            in_transit.append({
                "transfer_id": transfer.id, "transfer_no": transfer.transfer_no,
                "source_location_code": source.code if source else None,
                "destination_location_code": destination.code if destination else None,
                "sku": item.sku if item else None, "lot_code": source_lot.lot_code,
                "quantity": str(remaining),
            })
            transit_total += remaining
        return {
            "organization_id": organization_id,
            "balances": balances,
            "location_totals": [
                {**row, "on_hand": str(row["on_hand"]), "reserved": str(row["reserved"]),
                 "available": str(row["available"])}
                for row in location_totals.values()
            ],
            "in_transit": in_transit,
            "totals": {
                "on_hand": str(total_on_hand), "reserved": str(total_reserved),
                "available": str(total_available), "in_transit": str(transit_total),
            },
        }


def _count_quantity(value) -> Decimal:
    try:
        quantity = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise InventoryRuleError("Counted quantity must be a valid decimal number.")
    if not quantity.is_finite() or quantity < 0:
        raise InventoryRuleError("Counted quantity cannot be negative or non-finite.")
    rounded = quantity.quantize(Decimal("0.001"))
    if rounded < 0:
        raise InventoryRuleError("Counted quantity cannot be negative.")
    return rounded


def create_inventory_count(
    *, organization_id: str, location_id: str, count_no: str,
    lot_ids: list[str] | None = None, created_by: str | None = None,
    memo: str | None = None, started_at: datetime | None = None,
) -> str:
    """Snapshot lot balances at a location for a controlled physical count."""
    number = (count_no or "").strip()
    if not number:
        raise InventoryRuleError("Inventory count number is required.")
    if lot_ids is not None and (not lot_ids or len(set(lot_ids)) != len(lot_ids)):
        raise InventoryRuleError("Selected count lots must be a non-empty list without duplicates.")
    with session_scope() as db:
        location = db.scalar(select(StockLocation).where(
            StockLocation.id == location_id,
            StockLocation.organization_id == organization_id,
            StockLocation.is_active.is_(True),
        ).with_for_update())
        if location is None:
            raise InventoryRuleError("Count location must be active and belong to this organization.")
        query = select(InventoryLot).where(
            InventoryLot.organization_id == organization_id,
            InventoryLot.location_id == location_id,
        ).order_by(InventoryLot.lot_code)
        if lot_ids is not None:
            query = query.where(InventoryLot.id.in_(lot_ids))
        lots = list(db.scalars(query.with_for_update()))
        if not lots or (lot_ids is not None and {lot.id for lot in lots} != set(lot_ids)):
            raise InventoryRuleError("Count scope must contain existing lots from the selected location.")
        when = started_at or datetime.now(timezone.utc)
        count = InventoryCount(
            organization_id=organization_id, location_id=location_id,
            count_no=number, scope_type="selected" if lot_ids is not None else "location",
            status="open", started_at=when,
            created_by=created_by, memo=memo,
        )
        db.add(count)
        db.flush()
        for lot in lots:
            db.add(InventoryCountLine(
                count_id=count.id, lot_id=lot.id,
                system_quantity=Decimal(str(lot.quantity_on_hand)),
            ))
        db.add(AuditEvent(
            organization_id=organization_id, actor_user_id=created_by,
            event_code="inventory.count.created", entity_type="inventory_count",
            entity_id=count.id,
            details={"count_no": number, "location_id": location_id, "lot_count": len(lots)},
        ))
        return count.id


def record_inventory_count(
    *, count_id: str, organization_id: str, lot_id: str,
    counted_quantity, notes: str | None = None,
    actor_user_id: str | None = None,
) -> None:
    """Record or correct a physical count while the count session remains open."""
    amount = _count_quantity(counted_quantity)
    with session_scope() as db:
        count = db.scalar(select(InventoryCount).where(
            InventoryCount.id == count_id,
            InventoryCount.organization_id == organization_id,
        ).with_for_update())
        if count is None or count.status != "open":
            raise InventoryRuleError("Only an open inventory count can accept count results.")
        line = db.scalar(select(InventoryCountLine).where(
            InventoryCountLine.count_id == count.id,
            InventoryCountLine.lot_id == lot_id,
        ).with_for_update())
        if line is None:
            raise InventoryRuleError("Lot is not included in this inventory count.")
        line.counted_quantity = amount
        line.notes = notes
        line.counted_at = datetime.now(timezone.utc)
        line.counted_by = actor_user_id


def submit_inventory_count(
    *, count_id: str, organization_id: str, actor_user_id: str | None = None,
) -> None:
    """Submit a count only after every scoped lot has a physical count."""
    with session_scope() as db:
        count = db.scalar(select(InventoryCount).where(
            InventoryCount.id == count_id,
            InventoryCount.organization_id == organization_id,
        ).with_for_update())
        if count is None or count.status != "open":
            raise InventoryRuleError("Only an open inventory count can be submitted.")
        lines = list(db.scalars(select(InventoryCountLine).where(
            InventoryCountLine.count_id == count.id
        ).with_for_update()))
        if not lines or any(line.counted_quantity is None for line in lines):
            raise InventoryRuleError("Every lot in the count scope must be counted before submission.")
        count.status = "submitted"
        db.add(AuditEvent(
            organization_id=organization_id, actor_user_id=actor_user_id,
            event_code="inventory.count.submitted", entity_type="inventory_count",
            entity_id=count.id, details={"line_count": len(lines)},
        ))


def post_inventory_count(
    *, count_id: str, organization_id: str, actor_user_id: str | None = None,
) -> dict:
    """Post stock variances only when no stock movement occurred after the snapshot."""
    with session_scope() as db:
        count = db.scalar(select(InventoryCount).where(
            InventoryCount.id == count_id,
            InventoryCount.organization_id == organization_id,
        ).with_for_update())
        if count is None or count.status != "submitted":
            raise InventoryRuleError("Only a submitted inventory count can be posted.")
        location = db.scalar(select(StockLocation).where(
            StockLocation.id == count.location_id,
            StockLocation.organization_id == organization_id,
        ).with_for_update())
        if location is None:
            raise InventoryRuleError("Count location no longer exists.")
        lines = list(db.scalars(select(InventoryCountLine).where(
            InventoryCountLine.count_id == count.id
        ).with_for_update()))
        if not lines or any(line.counted_quantity is None for line in lines):
            raise InventoryRuleError("A complete physical count is required before posting.")
        if count.scope_type == "location":
            movement_after_snapshot = db.scalar(
                select(InventoryMovement.id)
                .join(InventoryLot, InventoryLot.id == InventoryMovement.lot_id)
                .where(
                    InventoryMovement.organization_id == organization_id,
                    InventoryLot.location_id == count.location_id,
                    InventoryMovement.occurred_at > count.started_at,
                ).limit(1)
            )
            lot_received_after_snapshot = db.scalar(select(InventoryLot.id).where(
                InventoryLot.organization_id == organization_id,
                InventoryLot.location_id == count.location_id,
                InventoryLot.received_at > count.started_at,
            ).limit(1))
            if movement_after_snapshot or lot_received_after_snapshot:
                raise InventoryRuleError("Stock moved into or within this location after the full-count snapshot; cancel and recount.")
        now = datetime.now(timezone.utc)
        adjustments = []
        positive_total = Decimal("0")
        negative_total = Decimal("0")
        for line in lines:
            lot = db.scalar(select(InventoryLot).where(
                InventoryLot.id == line.lot_id,
                InventoryLot.organization_id == organization_id,
                InventoryLot.location_id == count.location_id,
            ).with_for_update())
            if lot is None:
                raise InventoryRuleError("A counted lot moved or disappeared; cancel and recount the location.")
            later_movement = db.scalar(select(InventoryMovement.id).where(
                InventoryMovement.organization_id == organization_id,
                InventoryMovement.lot_id == lot.id,
                InventoryMovement.occurred_at > count.started_at,
            ).limit(1))
            if later_movement or Decimal(str(lot.quantity_on_hand)) != Decimal(str(line.system_quantity)):
                raise InventoryRuleError("Stock moved after the count snapshot; cancel this count and recount before posting.")
            counted = Decimal(str(line.counted_quantity))
            reserved = Decimal(str(lot.quantity_reserved))
            if counted < reserved:
                raise InventoryRuleError("Counted stock cannot be lower than quantity already reserved for commitments.")
            variance = counted - Decimal(str(line.system_quantity))
            adjustments.append((line, lot, variance))
            if variance > 0:
                positive_total += variance
            elif variance < 0:
                negative_total += abs(variance)
        for line, lot, variance in adjustments:
            line.variance_quantity = variance
            if variance == 0:
                continue
            lot.quantity_on_hand = Decimal(str(line.counted_quantity))
            db.add(InventoryMovement(
                organization_id=organization_id, lot_id=lot.id,
                movement_type="count_adjustment", quantity_delta=variance,
                from_location_id=count.location_id if variance < 0 else None,
                to_location_id=count.location_id if variance > 0 else None,
                source_type="inventory_count", source_id=count.id,
                occurred_at=now, actor_user_id=actor_user_id,
                memo=line.notes or f"Physical count adjustment {count.count_no}",
            ))
        count.status = "posted"
        count.posted_at = now
        db.add(AuditEvent(
            organization_id=organization_id, actor_user_id=actor_user_id,
            event_code="inventory.count.posted", entity_type="inventory_count",
            entity_id=count.id,
            details={
                "line_count": len(lines),
                "positive_adjustment": str(positive_total),
                "negative_adjustment": str(negative_total),
            },
        ))
        return {
            "status": "posted", "line_count": len(lines),
            "positive_adjustment": str(positive_total),
            "negative_adjustment": str(negative_total),
        }


def cancel_inventory_count(
    *, count_id: str, organization_id: str, actor_user_id: str | None = None,
) -> None:
    """Cancel an unposted count without applying any stock adjustment."""
    with session_scope() as db:
        count = db.scalar(select(InventoryCount).where(
            InventoryCount.id == count_id,
            InventoryCount.organization_id == organization_id,
        ).with_for_update())
        if count is None or count.status not in {"open", "submitted"}:
            raise InventoryRuleError("Only an unposted open or submitted count can be cancelled.")
        count.status = "cancelled"
        db.add(AuditEvent(
            organization_id=organization_id, actor_user_id=actor_user_id,
            event_code="inventory.count.cancelled", entity_type="inventory_count",
            entity_id=count.id, details={"count_no": count.count_no},
        ))
