"""Recovered scrap sales, cost of goods sold and controlled non-sale exits."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import func, select

from .db import session_scope
from .models import (
    AuditEvent, InventoryLot, InventoryMovement, InventoryReservation,
    JournalEntry, JournalLine, LedgerAccount, ProductionWasteDisposition,
    RecoveredScrapStockExit, SalesInvoice, SalesInvoiceAccountingRule,
    SalesInvoiceLine, SalesOrderLineReservation, SupplierAccountingRule, new_id,
)


class RecoveredScrapError(ValueError):
    """A recovered-scrap stock or accounting invariant was violated."""


def _allocated_carrying_value(db, disposition, quantity: Decimal, prior_quantity: Decimal | None = None) -> int:
    if prior_quantity is None:
        prior_quantity = Decimal(str(db.scalar(select(
            func.coalesce(func.sum(RecoveredScrapStockExit.quantity), 0)
        ).where(RecoveredScrapStockExit.lot_id == disposition.recovered_lot_id)) or 0))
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
                        RecoveredScrapStockExit.lot_id == lot.id)) or 0))) + quantity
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
