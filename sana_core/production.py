"""Production routing and outsourced-workflow services."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone
from sqlalchemy import select
from .db import session_scope
from .models import (
    AuditEvent, InventoryLot, InventoryMovement, ProductionMaterialRequirement,
    ProductionOperation, ProductionOrder, ProductionOutputReceipt, SalesOrder,
    StockItem, StockLocation,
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
        available_input = Decimal(previous.output_quantity) if previous else Decimal(order.planned_quantity)
        if incoming > available_input:
            raise ProductionRuleError("Operation input exceeds the quantity available from the previous stage.")
        later = db.scalar(select(ProductionOperation.id).where(
            ProductionOperation.production_order_id == order.id,
            ProductionOperation.sequence_no > operation.sequence_no,
        ).limit(1))
        is_final = later is None

        operation.actual_input_quantity = incoming
        operation.output_quantity = output
        operation.waste_quantity = waste
        operation.status = "completed"
        operation.completed_at = now
        if notes:
            operation.notes = notes

        receipt_id = None
        if is_final:
            if not output_location_id or not output_lot_code or not output_lot_code.strip():
                raise ProductionRuleError("Final operation requires an output warehouse location and lot code.")
            location = db.scalar(select(StockLocation).where(
                StockLocation.id == output_location_id,
                StockLocation.organization_id == order.organization_id,
                StockLocation.is_active.is_(True),
            ).with_for_update())
            if location is None:
                raise ProductionRuleError("Output location must be active and belong to this organization.")
            lot = InventoryLot(
                organization_id=order.organization_id,
                stock_item_id=order.output_stock_item_id,
                location_id=output_location_id,
                lot_code=output_lot_code.strip(),
                quantity_received=output,
                quantity_on_hand=output,
                quantity_reserved=Decimal("0"),
                quality_status="pending_inspection",
                received_at=now,
                memo=f"Production output for {order.order_no}",
            )
            db.add(lot)
            db.flush()
            db.add(InventoryMovement(
                organization_id=order.organization_id,
                lot_id=lot.id,
                movement_type="production_receipt",
                quantity_delta=output,
                to_location_id=output_location_id,
                source_type="production_order",
                source_id=order.id,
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
                quality_status="pending_inspection",
            )
            db.add(receipt)
            db.flush()
            receipt_id = receipt.id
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
