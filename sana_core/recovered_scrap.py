"""Recovered scrap sales, cost of goods sold and controlled non-sale exits."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import func, select

from .db import session_scope
from .models import (
    AuditEvent, InventoryLot, InventoryMovement, InventoryReservation, ProductionMaterialRequirement, ProductionOperation, ProductionOrder, StockItem,
    JournalEntry, JournalLine, LedgerAccount, ProductionWasteDisposition,
    RecoveredScrapStockExit, SalesInvoice, SalesInvoiceAccountingRule,
    SalesInvoiceLine, SalesOrderLineReservation, SupplierAccountingRule, new_id,
)


class RecoveredScrapError(ValueError):
    """A recovered-scrap stock or accounting invariant was violated."""


def _allocated_carrying_value(db, disposition, quantity: Decimal, prior_quantity: Decimal | None = None) -> int:
    if prior_quantity is None:
        prior_exits = db.scalar(select(
            func.coalesce(func.sum(RecoveredScrapStockExit.quantity), 0)
        ).where(RecoveredScrapStockExit.lot_id == disposition.recovered_lot_id))
        prior_issues = db.scalar(select(
            func.coalesce(func.sum(InventoryMovement.quantity_delta), 0)
        ).where(
            InventoryMovement.lot_id == disposition.recovered_lot_id,
            InventoryMovement.movement_type == "production_issue",
        ))
        prior_quantity = (
            Decimal(str(prior_exits or 0))
            + abs(Decimal(str(prior_issues or 0)))
        )
    prior_qty = prior_quantity
    total_qty = Decimal(str(disposition.quantity))
    before = int((Decimal(int(disposition.valuation_amount_minor)) * prior_qty
                  / total_qty).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    after_qty = prior_qty + quantity
    if after_qty > total_qty:
        raise RecoveredScrapError("Recovered scrap exits exceed the original recovered quantity.")
    after = int((Decimal(int(disposition.valuation_amount_minor)) * after_qty
                 / total_qty).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return after - before


def post_recovered_scrap_sale_cogs(
    *, invoice_id: str, actor_user_id: str | None = None,
) -> str:
    """Consume reserved recovered scrap sold on a posted standard sales invoice.

    Sales revenue/receivable is posted by post_sales_invoice_journal first.
    This function posts only inventory relief and COGS, avoiding duplicate revenue.
    """
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        invoice = db.scalar(select(SalesInvoice).where(
            SalesInvoice.id == invoice_id
        ).with_for_update())
        if invoice is None or invoice.status != "issued" or not invoice.accounting_journal_entry_id:
            raise RecoveredScrapError("Post the standard sales invoice before posting recovered-scrap cost of sales.")
        prior = list(db.scalars(select(RecoveredScrapStockExit).where(
            RecoveredScrapStockExit.invoice_id == invoice.id,
            RecoveredScrapStockExit.exit_type == "sale",
        )))
        if prior:
            journals = {row.journal_entry_id for row in prior}
            if len(journals) != 1:
                raise RecoveredScrapError("This invoice has inconsistent recovered-scrap cost journals.")
            return next(iter(journals))

        rule = db.scalar(select(SalesInvoiceAccountingRule).where(
            SalesInvoiceAccountingRule.organization_id == invoice.organization_id,
            SalesInvoiceAccountingRule.is_active.is_(True),
        ))
        stock_rule = db.scalar(select(SupplierAccountingRule).where(
            SupplierAccountingRule.organization_id == invoice.organization_id,
            SupplierAccountingRule.is_active.is_(True),
        ))
        if (rule is None or not rule.recovered_scrap_cogs_expense_account_id
                or stock_rule is None or not stock_rule.recoverable_waste_inventory_account_id):
            raise RecoveredScrapError("Configure recovered-scrap COGS expense and scrap inventory asset accounts.")
        cogs = db.get(LedgerAccount, rule.recovered_scrap_cogs_expense_account_id)
        asset = db.get(LedgerAccount, stock_rule.recoverable_waste_inventory_account_id)
        if (cogs is None or asset is None or not cogs.is_active or not asset.is_active
                or cogs.organization_id != invoice.organization_id or asset.organization_id != invoice.organization_id
                or cogs.account_type != "expense" or asset.account_type != "asset"
                or cogs.currency != invoice.currency or asset.currency != invoice.currency):
            raise RecoveredScrapError("Recovered-scrap COGS and inventory mappings must be active, correctly typed and match invoice currency.")

        invoice_lines = list(db.scalars(select(SalesInvoiceLine).where(
            SalesInvoiceLine.invoice_id == invoice.id
        ).order_by(SalesInvoiceLine.id)))
        if not invoice_lines:
            raise RecoveredScrapError("The sales invoice has no stock lines.")
        exits = []
        running_prior_by_lot = {}
        total_cost = 0
        for invoice_line in invoice_lines:
            links = list(db.scalars(select(SalesOrderLineReservation).where(
                SalesOrderLineReservation.sales_order_line_id == invoice_line.sales_order_line_id
            )))
            if not links:
                raise RecoveredScrapError("Every recovered-scrap sale line must have a reserved inventory lot.")
            line_qty = Decimal("0")
            for link in links:
                reservation = db.scalar(select(InventoryReservation).where(
                    InventoryReservation.id == link.inventory_reservation_id
                ).with_for_update())
                if reservation is None or reservation.status != "active":
                    raise RecoveredScrapError("Sales reservation is missing or already consumed.")
                lot = db.scalar(select(InventoryLot).where(
                    InventoryLot.id == reservation.lot_id
                ).with_for_update())
                if lot is None or lot.organization_id != invoice.organization_id or lot.stock_item_id != invoice_line.stock_item_id:
                    raise RecoveredScrapError("Reserved scrap lot does not match the invoice line.")
                disposition = db.scalar(select(ProductionWasteDisposition).where(
                    ProductionWasteDisposition.recovered_lot_id == lot.id,
                    ProductionWasteDisposition.organization_id == invoice.organization_id,
                ).with_for_update())
                if (disposition is None or disposition.disposition != "recoverable"
                        or not disposition.accounting_journal_entry_id
                        or disposition.valuation_amount_minor is None
                        or disposition.currency != invoice.currency
                        or lot.quality_status != "available"):
                    raise RecoveredScrapError("Every sold lot must be accepted, valued recovered scrap in the invoice currency.")
                quantity = Decimal(str(reservation.quantity))
                if quantity <= 0 or quantity > Decimal(str(lot.quantity_reserved)):
                    raise RecoveredScrapError("Reserved recovered-scrap quantity is invalid.")
                prior_quantity = running_prior_by_lot.get(lot.id)
                cost = _allocated_carrying_value(db, disposition, quantity, prior_quantity)
                running_prior_by_lot[lot.id] = (prior_quantity if prior_quantity is not None else
                    Decimal(str(db.scalar(select(func.coalesce(func.sum(RecoveredScrapStockExit.quantity), 0)).where(
                        RecoveredScrapStockExit.lot_id == lot.id)) or 0))
                    + abs(Decimal(str(db.scalar(select(func.coalesce(func.sum(InventoryMovement.quantity_delta), 0)).where(
                        InventoryMovement.lot_id == lot.id,
                        InventoryMovement.movement_type == "production_issue",
                    )) or 0)))) + quantity
                total_cost += cost
                line_qty += quantity
                exits.append((reservation, lot, disposition, quantity, cost))
            if line_qty != Decimal(str(invoice_line.quantity)):
                raise RecoveredScrapError("Reserved recovered-scrap quantity must exactly match the invoiced quantity.")

        entry = JournalEntry(
            organization_id=invoice.organization_id, branch_id=invoice.branch_id,
            entry_no=f"SCRAP-COGS-{invoice.id[:24]}",
            entry_date=now, description=f"Recovered scrap cost of sales — {invoice.invoice_no}",
            status="posted", source_type="recovered_scrap_sale_cogs",
            source_id=invoice.id, posted_at=now, created_by=actor_user_id,
        )
        db.add(entry)
        db.flush()
        if total_cost:
            db.add_all([
                JournalLine(journal_entry_id=entry.id, account_id=cogs.id,
                    description=f"Recovered scrap cost of sales — {invoice.invoice_no}",
                    debit_minor=total_cost, credit_minor=0, currency=invoice.currency),
                JournalLine(journal_entry_id=entry.id, account_id=asset.id,
                    description=f"Recovered scrap inventory relief — {invoice.invoice_no}",
                    debit_minor=0, credit_minor=total_cost, currency=invoice.currency),
            ])
        for reservation, lot, disposition, quantity, cost in exits:
            lot.quantity_reserved = Decimal(str(lot.quantity_reserved)) - quantity
            lot.quantity_on_hand = Decimal(str(lot.quantity_on_hand)) - quantity
            reservation.status = "fulfilled"
            db.add(InventoryMovement(
                organization_id=invoice.organization_id, lot_id=lot.id,
                movement_type="sale_dispatch", quantity_delta=-quantity,
                from_location_id=lot.location_id, source_type="sales_invoice",
                source_id=invoice.id, occurred_at=now, actor_user_id=actor_user_id,
                memo=f"Recovered scrap sold on {invoice.invoice_no}",
            ))
            db.add(RecoveredScrapStockExit(
                organization_id=invoice.organization_id,
                waste_disposition_id=disposition.id, lot_id=lot.id,
                reference=f"{invoice.invoice_no}:{lot.id}:{len(exits)}", exit_type="sale",
                quantity=quantity, amount_minor=cost, currency=invoice.currency,
                invoice_id=invoice.id, journal_entry_id=entry.id,
                created_by=actor_user_id, created_at=now,
            ))
        db.add(AuditEvent(
            organization_id=invoice.organization_id, actor_user_id=actor_user_id,
            event_code="recovered_scrap.sale_cost_posted",
            entity_type="sales_invoice", entity_id=invoice.id,
            details={"journal_entry_id": entry.id, "cost_minor": total_cost,
                     "currency": invoice.currency,
                     "lot_ids": [lot.id for _, lot, _, _, _ in exits]},
        ))
        return entry.id


def post_recovered_scrap_non_sale_exit(
    *, lot_id: str, quantity, reference: str, exit_type: str,
    reason: str, actor_user_id: str | None = None,
) -> dict:
    """Post controlled internal-use, disposal or donation exit at carrying value."""
    try:
        qty = Decimal(str(quantity)).quantize(Decimal("0.001"))
    except Exception as exc:
        raise RecoveredScrapError("Exit quantity must be a valid positive decimal.") from exc
    ref = (reference or "").strip()
    kind = (exit_type or "").strip().lower()
    memo = (reason or "").strip()
    if not qty.is_finite() or qty <= 0 or not ref or not memo:
        raise RecoveredScrapError("Positive quantity, unique reference and reason are required.")
    if kind not in {"internal_use", "disposal", "donation"}:
        raise RecoveredScrapError("Non-sale exit type must be internal_use, disposal or donation.")
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        if db.scalar(select(RecoveredScrapStockExit.id).where(
            RecoveredScrapStockExit.organization_id == db.scalar(
                select(InventoryLot.organization_id).where(InventoryLot.id == lot_id)
            ),
            RecoveredScrapStockExit.reference == ref,
        )):
            raise RecoveredScrapError("This stock-exit reference already exists.")
        lot = db.scalar(select(InventoryLot).where(InventoryLot.id == lot_id).with_for_update())
        if lot is None:
            raise RecoveredScrapError("Recovered scrap lot was not found.")
        disposition = db.scalar(select(ProductionWasteDisposition).where(
            ProductionWasteDisposition.recovered_lot_id == lot.id,
            ProductionWasteDisposition.organization_id == lot.organization_id,
        ).with_for_update())
        if (disposition is None or disposition.disposition != "recoverable"
                or not disposition.accounting_journal_entry_id
                or disposition.valuation_amount_minor is None
                or lot.quality_status != "available"):
            raise RecoveredScrapError("Only quality-accepted and valued recovered scrap can leave inventory.")
        if qty > Decimal(str(lot.quantity_on_hand)) - Decimal(str(lot.quantity_reserved)):
            raise RecoveredScrapError("Exit quantity exceeds unreserved available stock.")
        stock_rule = db.scalar(select(SupplierAccountingRule).where(
            SupplierAccountingRule.organization_id == lot.organization_id,
            SupplierAccountingRule.is_active.is_(True),
        ))
        if (stock_rule is None or not stock_rule.recoverable_waste_inventory_account_id
                or not stock_rule.production_waste_expense_account_id):
            raise RecoveredScrapError("Configure scrap inventory asset and waste/stock-exit expense accounts.")
        accounts = {a.id: a for a in db.scalars(select(LedgerAccount).where(
            LedgerAccount.id.in_([stock_rule.recoverable_waste_inventory_account_id,
                                  stock_rule.production_waste_expense_account_id]),
            LedgerAccount.organization_id == lot.organization_id,
            LedgerAccount.is_active.is_(True),
        ))}
        asset = accounts.get(stock_rule.recoverable_waste_inventory_account_id)
        expense = accounts.get(stock_rule.production_waste_expense_account_id)
        if (asset is None or expense is None or asset.account_type != "asset"
                or expense.account_type != "expense" or asset.currency != disposition.currency
                or expense.currency != disposition.currency):
            raise RecoveredScrapError("Scrap asset and exit expense accounts must be correctly typed and match carrying-value currency.")
        amount = _allocated_carrying_value(db, disposition, qty)
        entry = JournalEntry(
            organization_id=lot.organization_id, entry_no=f"SCRAP-EXIT-{new_id()[:24]}",
            entry_date=now, description=f"Recovered scrap {kind}: {memo}",
            status="posted", source_type="recovered_scrap_non_sale_exit",
            source_id=ref, posted_at=now, created_by=actor_user_id,
        )
        db.add(entry)
        db.flush()
        if amount:
            db.add_all([
                JournalLine(journal_entry_id=entry.id, account_id=expense.id,
                    description=f"Recovered scrap {kind}: {memo}",
                    debit_minor=amount, credit_minor=0, currency=asset.currency),
                JournalLine(journal_entry_id=entry.id, account_id=asset.id,
                    description=f"Recovered scrap inventory exit: {ref}",
                    debit_minor=0, credit_minor=amount, currency=asset.currency),
            ])
        lot.quantity_on_hand = Decimal(str(lot.quantity_on_hand)) - qty
        db.add(InventoryMovement(
            organization_id=lot.organization_id, lot_id=lot.id,
            movement_type="scrap_stock_exit", quantity_delta=-qty,
            from_location_id=lot.location_id, source_type="recovered_scrap_exit",
            source_id=ref, occurred_at=now, actor_user_id=actor_user_id,
            memo=memo,
        ))
        record = RecoveredScrapStockExit(
            organization_id=lot.organization_id, waste_disposition_id=disposition.id,
            lot_id=lot.id, reference=ref, exit_type=kind, quantity=qty,
            amount_minor=amount, currency=asset.currency, journal_entry_id=entry.id,
            created_by=actor_user_id, created_at=now,
        )
        db.add(record)
        db.flush()
        db.add(AuditEvent(
            organization_id=lot.organization_id, actor_user_id=actor_user_id,
            event_code="recovered_scrap.non_sale_exit_posted",
            entity_type="recovered_scrap_stock_exit", entity_id=record.id,
            details={"lot_id": lot.id, "quantity": str(qty), "amount_minor": amount,
                     "currency": asset.currency, "exit_type": kind, "reason": memo,
                     "journal_entry_id": entry.id},
        ))
        db.flush()
        return {"exit_id": record.id, "journal_entry_id": entry.id,
                "quantity": str(qty), "amount_minor": amount, "currency": asset.currency}


def get_production_waste_lifecycle_report(
    *, organization_id: str, production_order_id: str | None = None,
) -> dict:
    """Trace measured production waste through recovery, reuse, sale and final stock.

    Quantities are reported in each production order's base unit. Monetary
    values are kept in integer minor units and grouped by currency; unknown
    values remain null rather than being inferred.
    """
    with session_scope() as db:
        operation_query = select(ProductionOperation).join(
            ProductionOrder, ProductionOrder.id == ProductionOperation.production_order_id
        ).where(ProductionOrder.organization_id == organization_id)
        if production_order_id:
            operation_query = operation_query.where(
                ProductionOrder.id == production_order_id
            )
        operations = list(db.scalars(operation_query.order_by(
            ProductionOrder.order_no, ProductionOperation.sequence_no
        )))
        if production_order_id and not operations:
            order_exists = db.scalar(select(ProductionOrder.id).where(
                ProductionOrder.id == production_order_id,
                ProductionOrder.organization_id == organization_id,
            ))
            if not order_exists:
                raise RecoveredScrapError("Production order was not found in this organization.")

        operation_rows = []
        totals = {
            "measured_waste_quantity": Decimal("0"),
            "classified_quantity": Decimal("0"),
            "unclassified_quantity": Decimal("0"),
            "recoverable_quantity": Decimal("0"),
            "nonrecoverable_quantity": Decimal("0"),
            "reused_quantity": Decimal("0"),
            "sold_quantity": Decimal("0"),
            "other_exit_quantity": Decimal("0"),
            "on_hand_quantity": Decimal("0"),
            "reserved_quantity": Decimal("0"),
            "available_quantity": Decimal("0"),
        }
        value_totals: dict[str, dict[str, int]] = {}

        for operation in operations:
            order = db.get(ProductionOrder, operation.production_order_id)
            if order is None:
                continue
            dispositions = list(db.scalars(select(ProductionWasteDisposition).where(
                ProductionWasteDisposition.organization_id == organization_id,
                ProductionWasteDisposition.operation_id == operation.id,
            ).order_by(ProductionWasteDisposition.created_at, ProductionWasteDisposition.id)))
            classified = sum((Decimal(str(row.quantity)) for row in dispositions), Decimal("0"))
            measured = Decimal(str(operation.waste_quantity or 0))
            op_row = {
                "production_order_id": order.id,
                "production_order_no": order.order_no,
                "operation_id": operation.id,
                "operation_code": operation.operation_code,
                "operation_title": operation.title,
                "operation_status": operation.status,
                "base_unit": order.base_unit,
                "measured_waste_quantity": str(measured),
                "classified_quantity": str(classified),
                "unclassified_quantity": str(max(Decimal("0"), measured - classified)),
                "dispositions": [],
            }
            totals["measured_waste_quantity"] += measured
            totals["classified_quantity"] += classified
            totals["unclassified_quantity"] += max(Decimal("0"), measured - classified)

            for disposition in dispositions:
                row = {
                    "disposition_id": disposition.id,
                    "reference": disposition.reference,
                    "classification": disposition.disposition,
                    "quantity": str(disposition.quantity),
                    "reason": disposition.reason,
                    "valuation_amount_minor": disposition.valuation_amount_minor,
                    "currency": disposition.currency,
                    "valuation_journal_entry_id": disposition.accounting_journal_entry_id,
                    "recovered_lot_id": disposition.recovered_lot_id,
                    "recovered_item_id": disposition.recovered_stock_item_id,
                    "recovered_item_title": None,
                    "lot_code": None,
                    "quality_status": None,
                    "reused_quantity": "0",
                    "sold_quantity": "0",
                    "other_exit_quantity": "0",
                    "on_hand_quantity": "0",
                    "reserved_quantity": "0",
                    "available_quantity": "0",
                    "remaining_carrying_value_minor": None,
                    "exits": [],
                    "production_reuse": [],
                    "valuation_status": "unvalued",
                }
                if disposition.disposition == "recoverable":
                    totals["recoverable_quantity"] += Decimal(str(disposition.quantity))
                elif disposition.disposition == "nonrecoverable":
                    totals["nonrecoverable_quantity"] += Decimal(str(disposition.quantity))

                if disposition.recovered_stock_item_id:
                    item = db.get(StockItem, disposition.recovered_stock_item_id)
                    row["recovered_item_title"] = item.title if item else None
                if disposition.recovered_lot_id:
                    lot = db.get(InventoryLot, disposition.recovered_lot_id)
                    if lot is not None:
                        row["lot_code"] = lot.lot_code
                        row["quality_status"] = lot.quality_status
                        on_hand = Decimal(str(lot.quantity_on_hand))
                        reserved = Decimal(str(lot.quantity_reserved))
                        row["on_hand_quantity"] = str(on_hand)
                        row["reserved_quantity"] = str(reserved)
                        row["available_quantity"] = str(max(Decimal("0"), on_hand - reserved))
                        totals["on_hand_quantity"] += on_hand
                        totals["reserved_quantity"] += reserved
                        totals["available_quantity"] += max(Decimal("0"), on_hand - reserved)

                        exits = list(db.scalars(select(RecoveredScrapStockExit).where(
                            RecoveredScrapStockExit.organization_id == organization_id,
                            RecoveredScrapStockExit.waste_disposition_id == disposition.id,
                        ).order_by(RecoveredScrapStockExit.created_at, RecoveredScrapStockExit.id)))
                        movements = list(db.scalars(select(InventoryMovement).where(
                            InventoryMovement.organization_id == organization_id,
                            InventoryMovement.lot_id == lot.id,
                            InventoryMovement.movement_type == "production_issue",
                        ).order_by(InventoryMovement.occurred_at, InventoryMovement.id)))
                        requirement_ids = {m.source_id for m in movements if m.source_id}
                        requirements = {}
                        if requirement_ids:
                            req_rows = db.scalars(select(ProductionMaterialRequirement).where(
                                ProductionMaterialRequirement.id.in_(requirement_ids)
                            ))
                            requirements = {r.id: r for r in req_rows}
                        consuming_order_ids = {r.production_order_id for r in requirements.values()}
                        consuming_orders = {}
                        if consuming_order_ids:
                            consuming_orders = {o.id: o for o in db.scalars(select(ProductionOrder).where(
                                ProductionOrder.id.in_(consuming_order_ids)
                            ))}

                        events = []
                        for movement in movements:
                            requirement = requirements.get(movement.source_id)
                            consumer = consuming_orders.get(requirement.production_order_id) if requirement else None
                            qty = abs(Decimal(str(movement.quantity_delta)))
                            events.append({
                                "sort_at": movement.occurred_at,
                                "sort_id": movement.id,
                                "kind": "production_reuse",
                                "quantity": qty,
                                "reference": consumer.order_no if consumer else movement.source_id,
                                "production_order_id": consumer.id if consumer else None,
                                "production_order_no": consumer.order_no if consumer else None,
                            })
                        for exit_record in exits:
                            events.append({
                                "sort_at": exit_record.created_at,
                                "sort_id": exit_record.id,
                                "kind": exit_record.exit_type,
                                "quantity": Decimal(str(exit_record.quantity)),
                                "reference": exit_record.reference,
                                "invoice_id": exit_record.invoice_id,
                                "journal_entry_id": exit_record.journal_entry_id,
                                "amount_minor": int(exit_record.amount_minor),
                            })
                        events.sort(key=lambda e: (e["sort_at"], e["sort_id"]))

                        total_qty = Decimal(str(lot.quantity_received))
                        original_value = (
                            int(disposition.valuation_amount_minor)
                            if disposition.valuation_amount_minor is not None else None
                        )
                        consumed_before = Decimal("0")
                        allocated_value = 0
                        for event in events:
                            qty = event["quantity"]
                            consumed_after = consumed_before + qty
                            event_value = None
                            if original_value is not None and total_qty > 0:
                                before_value = int((Decimal(original_value) * consumed_before / total_qty).quantize(
                                    Decimal("1"), rounding=ROUND_HALF_UP
                                ))
                                after_value = int((Decimal(original_value) * consumed_after / total_qty).quantize(
                                    Decimal("1"), rounding=ROUND_HALF_UP
                                ))
                                event_value = after_value - before_value
                                allocated_value += event_value
                            consumed_before = consumed_after
                            event_row = {
                                "type": event["kind"],
                                "quantity": str(qty),
                                "reference": event["reference"],
                                "amount_minor": event_value if event_value is not None else event.get("amount_minor"),
                                "currency": disposition.currency,
                                "journal_entry_id": event.get("journal_entry_id"),
                                "invoice_id": event.get("invoice_id"),
                                "production_order_id": event.get("production_order_id"),
                                "production_order_no": event.get("production_order_no"),
                            }
                            if event["kind"] == "production_reuse":
                                row["production_reuse"].append(event_row)
                                row["reused_quantity"] = str(Decimal(row["reused_quantity"]) + qty)
                                totals["reused_quantity"] += qty
                            elif event["kind"] == "sale":
                                row["sold_quantity"] = str(Decimal(row["sold_quantity"]) + qty)
                                totals["sold_quantity"] += qty
                                row["exits"].append(event_row)
                            else:
                                row["other_exit_quantity"] = str(Decimal(row["other_exit_quantity"]) + qty)
                                totals["other_exit_quantity"] += qty
                                row["exits"].append(event_row)

                        if original_value is not None:
                            row["remaining_carrying_value_minor"] = max(0, original_value - allocated_value)
                            row["valuation_status"] = "valued"
                            if disposition.currency:
                                currency_totals = value_totals.setdefault(disposition.currency, {
                                    "capitalized_minor": 0, "reused_minor": 0,
                                    "sold_minor": 0, "other_exit_minor": 0,
                                    "remaining_minor": 0,
                                })
                                currency_totals["capitalized_minor"] += original_value
                                currency_totals["remaining_minor"] += row["remaining_carrying_value_minor"]
                                for event_row in row["production_reuse"]:
                                    currency_totals["reused_minor"] += event_row["amount_minor"] or 0
                                for event_row in row["exits"]:
                                    key = "sold_minor" if event_row["type"] == "sale" else "other_exit_minor"
                                    currency_totals[key] += event_row["amount_minor"] or 0
                            if consumed_before > total_qty:
                                row["valuation_status"] = "quantity_exit_exceeds_original_lot"
                        else:
                            row["valuation_status"] = "unvalued"
                op_row["dispositions"].append(row)
            operation_rows.append(op_row)

        return {
            "organization_id": organization_id,
            "production_order_id": production_order_id,
            "operation_count": len(operation_rows),
            "summary": {key: str(value) for key, value in totals.items()},
            "value_summary_by_currency": value_totals,
            "operations": operation_rows,
            "notes": [
                "Monetary totals are separated by currency; no cross-currency aggregation is performed.",
                "Unvalued scrap is shown without an estimated monetary value.",
                "Production reuse is traced from production issue movements and linked material requirements.",
                "Remaining carrying value is allocated cumulatively in integer minor units across reuse, sale and other exits.",
            ],
        }
