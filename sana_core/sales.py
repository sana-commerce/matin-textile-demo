"""CRM, customer pricing and inventory-backed sales order services."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from datetime import datetime, timedelta, timezone
from sqlalchemy import func, select
from .db import session_scope
from .models import (
    AuditEvent, CustomerAccount, CustomerReceipt, CustomerReceiptAllocation, InventoryLot,
    InventoryMovement, InventoryReservation, JournalEntry, JournalLine, LedgerAccount,
    Organization, Person, SalesReturn, SalesReturnLine, StockLocation,
    PriceList, PriceListItem, SalesDocumentSequence, SalesInvoice, SalesInvoiceAccountingRule,
    SalesInvoiceLine, SalesOrder, SalesOrderLine,
    SalesOrderLineReservation, StockItem, new_id,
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







def _customer_receivable_exposure(db, customer: CustomerAccount) -> int:
    open_orders = int(db.scalar(select(
        func.coalesce(func.sum(SalesOrder.total_minor), 0)
    ).outerjoin(
        SalesInvoice, SalesInvoice.sales_order_id == SalesOrder.id
    ).where(
        SalesOrder.organization_id == customer.organization_id,
        SalesOrder.customer_account_id == customer.id,
        SalesOrder.currency == customer.credit_currency,
        SalesOrder.status.in_({"confirmed", "processing", "partially_delivered"}),
        SalesInvoice.id.is_(None),
    )) or 0)
    invoices = list(db.scalars(select(SalesInvoice).where(
        SalesInvoice.organization_id == customer.organization_id,
        SalesInvoice.customer_account_id == customer.id,
        SalesInvoice.currency == customer.credit_currency,
        SalesInvoice.status.in_({"issued", "partially_paid", "partially_credited"}),
    )))
    invoice_balance = 0
    for invoice in invoices:
        paid = int(db.scalar(select(
            func.coalesce(func.sum(CustomerReceiptAllocation.amount_minor), 0)
        ).where(CustomerReceiptAllocation.invoice_id == invoice.id)) or 0)
        credited = int(db.scalar(select(
            func.coalesce(func.sum(SalesReturn.total_minor), 0)
        ).where(
            SalesReturn.invoice_id == invoice.id,
            SalesReturn.status.in_({"accepted_restock", "accepted_quarantine"}),
        )) or 0)
        invoice_balance += max(0, int(invoice.total_minor) - paid - credited)
    return open_orders + invoice_balance


def _credit_position(db, order: SalesOrder, customer: CustomerAccount) -> dict:
    exposure = _customer_receivable_exposure(db, customer)
    order_has_invoice = db.scalar(select(SalesInvoice.id).where(
        SalesInvoice.sales_order_id == order.id
    )) is not None
    if (
        not order_has_invoice
        and order.status in {"confirmed", "processing", "partially_delivered"}
        and order.currency == customer.credit_currency
    ):
        exposure = max(0, exposure - int(order.total_minor))
    same_currency = order.currency == customer.credit_currency
    order_total = 0 if order_has_invoice else int(order.total_minor)
    projected = exposure + order_total if same_currency else None
    limit = int(customer.credit_limit_minor)
    requires_approval = bool(
        customer.credit_control_enabled
        and not order_has_invoice
        and (not same_currency or projected is None or projected > limit)
    )
    return {
        "customer_account_id": customer.id,
        "credit_control_enabled": bool(customer.credit_control_enabled),
        "credit_currency": customer.credit_currency,
        "order_currency": order.currency,
        "existing_exposure_minor": exposure,
        "order_total_minor": order_total,
        "credit_limit_minor": limit,
        "projected_exposure_minor": projected,
        "remaining_before_order_minor": limit - exposure if same_currency else None,
        "requires_approval": requires_approval,
        "currency_mismatch": not same_currency,
        "order_already_invoiced": order_has_invoice,
    }


def configure_customer_credit_terms(
    *,
    customer_account_id: str,
    credit_limit_minor: int,
    credit_currency: str,
    enabled: bool,
    payment_terms_days: int = 0,
    actor_user_id: str | None = None,
) -> None:
    limit = int(credit_limit_minor)
    terms = int(payment_terms_days)
    currency = credit_currency.strip().upper()
    if limit < 0 or terms < 0 or not currency:
        raise SalesRuleError("Credit limit, currency and payment terms must be valid.")
    with session_scope() as db:
        customer = db.scalar(select(CustomerAccount).where(
            CustomerAccount.id == customer_account_id
        ).with_for_update())
        if customer is None:
            raise SalesRuleError("Customer account was not found.")
        customer.credit_limit_minor = limit
        customer.credit_currency = currency
        customer.credit_control_enabled = bool(enabled)
        customer.payment_terms_days = terms
        db.add(AuditEvent(
            organization_id=customer.organization_id,
            actor_user_id=actor_user_id,
            event_code="crm.customer.credit_terms_updated",
            entity_type="customer_account",
            entity_id=customer.id,
            details={
                "credit_limit_minor": limit,
                "credit_currency": currency,
                "credit_control_enabled": bool(enabled),
                "payment_terms_days": terms,
            },
        ))


def get_customer_credit_summary(customer_account_id: str) -> dict:
    with session_scope() as db:
        customer = db.get(CustomerAccount, customer_account_id)
        if customer is None:
            raise SalesRuleError("Customer account was not found.")
        exposure = _customer_receivable_exposure(db, customer)
        limit = int(customer.credit_limit_minor)
        return {
            "customer_account_id": customer.id,
            "credit_control_enabled": bool(customer.credit_control_enabled),
            "credit_currency": customer.credit_currency,
            "credit_limit_minor": limit,
            "open_order_exposure_minor": exposure,
            "remaining_credit_minor": limit - exposure,
            "over_limit_minor": max(0, exposure - limit),
            "payment_terms_days": int(customer.payment_terms_days),
        }


def evaluate_sales_order_credit(order_id: str) -> dict:
    """Calculate open confirmed-order exposure without changing order state."""
    with session_scope() as db:
        order = db.get(SalesOrder, order_id)
        if order is None:
            raise SalesRuleError("Sales order was not found.")
        customer = db.get(CustomerAccount, order.customer_account_id)
        if customer is None:
            raise SalesRuleError("Customer account was not found.")
        return _credit_position(db, order, customer)


def approve_sales_order_credit(
    *,
    order_id: str,
    actor_user_id: str | None,
    reason: str,
) -> None:
    explanation = reason.strip()
    if not explanation:
        raise SalesRuleError("A reason is required for a credit override.")
    with session_scope() as db:
        order = db.scalar(select(SalesOrder).where(
            SalesOrder.id == order_id
        ).with_for_update())
        if order is None or order.status != "pending_credit_approval":
            raise SalesRuleError("Only an order awaiting credit approval can be approved.")
        if order.credit_approval_status != "pending":
            raise SalesRuleError("Order is not awaiting a credit decision.")
        order.credit_approval_status = "approved"
        order.credit_decided_by = actor_user_id
        order.credit_decided_at = datetime.now(timezone.utc)
        order.credit_decision_reason = explanation
        db.add(AuditEvent(
            organization_id=order.organization_id,
            actor_user_id=actor_user_id,
            event_code="sales.order.credit_approved",
            entity_type="sales_order",
            entity_id=order.id,
            details={"reason": explanation, "total_minor": int(order.total_minor)},
        ))


def reject_sales_order_credit(
    *,
    order_id: str,
    actor_user_id: str | None,
    reason: str,
) -> None:
    explanation = reason.strip()
    if not explanation:
        raise SalesRuleError("A reason is required to reject a credit request.")
    with session_scope() as db:
        order = db.scalar(select(SalesOrder).where(
            SalesOrder.id == order_id
        ).with_for_update())
        if order is None or order.status != "pending_credit_approval":
            raise SalesRuleError("Only an order awaiting credit approval can be rejected.")
        if order.credit_approval_status != "pending":
            raise SalesRuleError("Order is not awaiting a credit decision.")
        order.credit_approval_status = "rejected"
        order.status = "credit_rejected"
        order.credit_decided_by = actor_user_id
        order.credit_decided_at = datetime.now(timezone.utc)
        order.credit_decision_reason = explanation
        db.add(AuditEvent(
            organization_id=order.organization_id,
            actor_user_id=actor_user_id,
            event_code="sales.order.credit_rejected",
            entity_type="sales_order",
            entity_id=order.id,
            details={"reason": explanation, "total_minor": int(order.total_minor)},
        ))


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
        if order.status not in {"draft", "pending_credit_approval"}:
            raise SalesRuleError("Only draft or credit-approved pending orders can be confirmed.")
        customer = db.get(CustomerAccount, order.customer_account_id)
        if customer is None or not customer.is_active:
            raise SalesRuleError("Active customer account was not found.")
        credit_position = _credit_position(db, order, customer)
        if credit_position["requires_approval"]:
            if order.credit_approval_status == "rejected":
                raise SalesRuleError("This order's credit request was rejected.")
            if order.credit_approval_status != "approved":
                if order.status == "pending_credit_approval":
                    raise SalesRuleError("This order is awaiting a manager's credit decision.")
                order.status = "pending_credit_approval"
                order.credit_approval_status = "pending"
                db.add(AuditEvent(
                    organization_id=order.organization_id,
                    actor_user_id=actor_user_id,
                    event_code="sales.order.credit_approval_requested",
                    entity_type="sales_order",
                    entity_id=order.id,
                    details=credit_position,
                ))
                return
        elif order.credit_approval_status not in {"approved", "rejected"}:
            order.credit_approval_status = "not_required"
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


def issue_sales_invoice(
    *,
    order_id: str,
    discount_minor: int = 0,
    tax_rate_bps: int = 0,
    freight_minor: int = 0,
    salesperson_person_id: str | None = None,
    commission_rate_bps: int = 0,
    created_by: str | None = None,
    notes: str | None = None,
) -> str:
    """Issue one immutable, sequential invoice from a confirmed order."""
    discount = int(discount_minor)
    freight = int(freight_minor)
    tax_rate = int(tax_rate_bps)
    commission_rate = int(commission_rate_bps)
    if discount < 0 or freight < 0:
        raise SalesRuleError("Discount and freight cannot be negative.")
    if not 0 <= tax_rate <= 10000 or not 0 <= commission_rate <= 10000:
        raise SalesRuleError("Tax and commission rates must be between 0 and 10000 basis points.")
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        order = db.scalar(select(SalesOrder).where(
            SalesOrder.id == order_id
        ).with_for_update())
        if order is None:
            raise SalesRuleError("Sales order was not found.")
        if order.status not in {"confirmed", "processing", "partially_delivered", "delivered"}:
            raise SalesRuleError("Only confirmed orders can be invoiced.")
        if db.scalar(select(SalesInvoice.id).where(SalesInvoice.sales_order_id == order.id)):
            raise SalesRuleError("This sales order already has an invoice.")
        organization = db.scalar(select(Organization).where(
            Organization.id == order.organization_id
        ).with_for_update())
        if organization is None or not organization.is_active:
            raise SalesRuleError("Active organization was not found.")
        if order.branch_id:
            from .models import Branch
            branch = db.get(Branch, order.branch_id)
            if branch is None or branch.organization_id != order.organization_id:
                raise SalesRuleError("Sales order branch does not belong to its organization.")
        customer = db.get(CustomerAccount, order.customer_account_id)
        person = db.get(Person, customer.person_id) if customer else None
        if customer is None or person is None:
            raise SalesRuleError("Invoice customer identity was not found.")
        if salesperson_person_id:
            salesperson = db.get(Person, salesperson_person_id)
            if salesperson is None or not salesperson.is_active:
                raise SalesRuleError("Active salesperson identity was not found.")
        lines = list(db.scalars(select(SalesOrderLine).where(
            SalesOrderLine.sales_order_id == order.id
        ).order_by(SalesOrderLine.id)))
        if not lines:
            raise SalesRuleError("An invoice requires at least one order line.")
        subtotal = sum(int(line.line_total_minor) for line in lines)
        if discount > subtotal:
            raise SalesRuleError("Invoice discount cannot exceed the subtotal.")
        taxable = subtotal - discount
        tax = (taxable * tax_rate + 5000) // 10000
        commission = (taxable * commission_rate + 5000) // 10000
        total = taxable + tax + freight
        year = now.year
        sequence = db.scalar(select(SalesDocumentSequence).where(
            SalesDocumentSequence.organization_id == order.organization_id,
            SalesDocumentSequence.document_type == "invoice",
            SalesDocumentSequence.fiscal_year == year,
            SalesDocumentSequence.branch_key == (order.branch_id or "GLOBAL"),
        ).with_for_update())
        if sequence is None:
            sequence = SalesDocumentSequence(
                organization_id=order.organization_id,
                document_type="invoice",
                fiscal_year=year,
                branch_key=order.branch_id or "GLOBAL",
                next_number=1,
            )
            db.add(sequence)
            db.flush()
        number = int(sequence.next_number)
        sequence.next_number = number + 1
        invoice_no = f"{organization.code.upper()}-INV-{year}-{number:06d}"
        invoice = SalesInvoice(
            organization_id=order.organization_id,
            branch_id=order.branch_id,
            sales_order_id=order.id,
            customer_account_id=customer.id,
            invoice_no=invoice_no,
            invoice_date=now,
            issued_at=now,
            due_date=now + timedelta(days=max(0, int(customer.payment_terms_days))),
            status="issued",
            currency=order.currency,
            customer_name_snapshot=person.display_name,
            subtotal_minor=subtotal,
            discount_minor=discount,
            taxable_minor=taxable,
            tax_rate_bps=tax_rate,
            tax_minor=tax,
            freight_minor=freight,
            total_minor=total,
            salesperson_person_id=salesperson_person_id,
            commission_rate_bps=commission_rate,
            commission_minor=commission,
            notes=notes,
            created_by=created_by,
        )
        db.add(invoice)
        db.flush()
        for line in lines:
            db.add(SalesInvoiceLine(
                invoice_id=invoice.id,
                sales_order_line_id=line.id,
                stock_item_id=line.stock_item_id,
                description_snapshot=line.description,
                quantity=line.quantity,
                unit_price_minor=line.unit_price_minor,
                line_total_minor=line.line_total_minor,
                currency=line.currency,
            ))
        db.add(AuditEvent(
            organization_id=order.organization_id,
            actor_user_id=created_by,
            event_code="sales.invoice.issued",
            entity_type="sales_invoice",
            entity_id=invoice.id,
            details={
                "invoice_no": invoice_no,
                "order_id": order.id,
                "subtotal_minor": subtotal,
                "discount_minor": discount,
                "tax_minor": tax,
                "freight_minor": freight,
                "total_minor": total,
                "commission_minor": commission,
            },
        ))
        return invoice.id


def get_sales_invoice(invoice_id: str) -> dict:
    with session_scope() as db:
        invoice = db.get(SalesInvoice, invoice_id)
        if invoice is None:
            raise SalesRuleError("Sales invoice was not found.")
        lines = list(db.scalars(select(SalesInvoiceLine).where(
            SalesInvoiceLine.invoice_id == invoice.id
        ).order_by(SalesInvoiceLine.id)))
        paid_minor = int(db.scalar(select(
            func.coalesce(func.sum(CustomerReceiptAllocation.amount_minor), 0)
        ).where(CustomerReceiptAllocation.invoice_id == invoice.id)) or 0)
        credited_minor = int(db.scalar(select(
            func.coalesce(func.sum(SalesReturn.total_minor), 0)
        ).where(
            SalesReturn.invoice_id == invoice.id,
            SalesReturn.status.in_({"accepted_restock", "accepted_quarantine"}),
        )) or 0)
        return {
            "id": invoice.id,
            "invoice_no": invoice.invoice_no,
            "status": invoice.status,
            "invoice_date": invoice.invoice_date,
            "due_date": invoice.due_date,
            "customer_name": invoice.customer_name_snapshot,
            "currency": invoice.currency,
            "subtotal_minor": int(invoice.subtotal_minor),
            "discount_minor": int(invoice.discount_minor),
            "taxable_minor": int(invoice.taxable_minor),
            "tax_rate_bps": int(invoice.tax_rate_bps),
            "tax_minor": int(invoice.tax_minor),
            "freight_minor": int(invoice.freight_minor),
            "total_minor": int(invoice.total_minor),
            "paid_minor": paid_minor,
            "credited_minor": credited_minor,
            "outstanding_minor": max(0, int(invoice.total_minor) - paid_minor - credited_minor),
            "salesperson_person_id": invoice.salesperson_person_id,
            "commission_rate_bps": int(invoice.commission_rate_bps),
            "commission_minor": int(invoice.commission_minor),
            "lines": [{
                "stock_item_id": line.stock_item_id,
                "description": line.description_snapshot,
                "quantity": str(line.quantity),
                "unit_price_minor": int(line.unit_price_minor),
                "line_total_minor": int(line.line_total_minor),
                "currency": line.currency,
            } for line in lines],
        }


def configure_sales_invoice_accounting(
    *,
    organization_id: str,
    receivable_account_id: str,
    sales_revenue_account_id: str,
    tax_payable_account_id: str | None = None,
    freight_revenue_account_id: str | None = None,
    commission_expense_account_id: str | None = None,
    commission_payable_account_id: str | None = None,
    cash_account_id: str | None = None,
    bank_account_id: str | None = None,
    recovered_scrap_cogs_expense_account_id: str | None = None,
) -> str:
    """Configure ledger mappings per organization; no global account codes are assumed."""
    if receivable_account_id == sales_revenue_account_id:
        raise SalesRuleError("Receivable and revenue accounts must be different.")
    if bool(commission_expense_account_id) != bool(commission_payable_account_id):
        raise SalesRuleError("Both commission expense and commission payable accounts must be configured together.")
    ids = {
        receivable_account_id, sales_revenue_account_id,
        *([tax_payable_account_id] if tax_payable_account_id else []),
        *([freight_revenue_account_id] if freight_revenue_account_id else []),
        *([commission_expense_account_id] if commission_expense_account_id else []),
        *([commission_payable_account_id] if commission_payable_account_id else []),
        *([cash_account_id] if cash_account_id else []),
        *([bank_account_id] if bank_account_id else []),
        *([recovered_scrap_cogs_expense_account_id] if recovered_scrap_cogs_expense_account_id else []),
    }
    with session_scope() as db:
        accounts = list(db.scalars(select(LedgerAccount).where(
            LedgerAccount.id.in_(ids),
            LedgerAccount.organization_id == organization_id,
            LedgerAccount.is_active.is_(True),
        )))
        if {account.id for account in accounts} != ids:
            raise SalesRuleError("Every invoice ledger account must be active and belong to this organization.")
        if recovered_scrap_cogs_expense_account_id:
            cogs_account = next(account for account in accounts if account.id == recovered_scrap_cogs_expense_account_id)
            if cogs_account.account_type != "expense":
                raise SalesRuleError("Recovered-scrap cost of sales must map to an expense account.")
        if len({account.currency for account in accounts}) != 1:
            raise SalesRuleError("All invoice ledger accounts must use the same currency.")
        rule = db.scalar(select(SalesInvoiceAccountingRule).where(
            SalesInvoiceAccountingRule.organization_id == organization_id
        ).with_for_update())
        values = {
            "receivable_account_id": receivable_account_id,
            "sales_revenue_account_id": sales_revenue_account_id,
            "tax_payable_account_id": tax_payable_account_id,
            "freight_revenue_account_id": freight_revenue_account_id,
            "commission_expense_account_id": commission_expense_account_id,
            "commission_payable_account_id": commission_payable_account_id,
            "cash_account_id": cash_account_id,
            "bank_account_id": bank_account_id,
            "recovered_scrap_cogs_expense_account_id": recovered_scrap_cogs_expense_account_id,
            "is_active": True,
        }
        if rule is None:
            rule = SalesInvoiceAccountingRule(organization_id=organization_id, **values)
            db.add(rule)
        else:
            for key, value in values.items():
                setattr(rule, key, value)
        db.flush()
        return rule.id


def post_sales_invoice_journal(
    *,
    invoice_id: str,
    created_by: str | None = None,
) -> str:
    """Post an invoice and its receivable/revenue/tax/freight/commission journal atomically."""
    from .finance import validate_journal_lines

    with session_scope() as db:
        invoice = db.scalar(select(SalesInvoice).where(
            SalesInvoice.id == invoice_id
        ).with_for_update())
        if invoice is None or invoice.status != "issued":
            raise SalesRuleError("Only an issued sales invoice can be posted.")
        if invoice.accounting_journal_entry_id:
            return invoice.accounting_journal_entry_id
        rule = db.scalar(select(SalesInvoiceAccountingRule).where(
            SalesInvoiceAccountingRule.organization_id == invoice.organization_id,
            SalesInvoiceAccountingRule.is_active.is_(True),
        ))
        if rule is None:
            raise SalesRuleError("Sales invoice accounting is not configured for this organization.")
        required = {rule.receivable_account_id, rule.sales_revenue_account_id}
        if invoice.tax_minor:
            if not rule.tax_payable_account_id:
                raise SalesRuleError("A tax payable account is required for invoices with tax.")
            required.add(rule.tax_payable_account_id)
        if invoice.freight_minor:
            if not rule.freight_revenue_account_id:
                raise SalesRuleError("A freight revenue account is required for invoices with freight.")
            required.add(rule.freight_revenue_account_id)
        if invoice.commission_minor:
            if not rule.commission_expense_account_id or not rule.commission_payable_account_id:
                raise SalesRuleError("Commission expense and payable accounts are required for this invoice.")
            required.update({rule.commission_expense_account_id, rule.commission_payable_account_id})
        accounts = {
            account.id: account
            for account in db.scalars(select(LedgerAccount).where(
                LedgerAccount.id.in_(required),
                LedgerAccount.organization_id == invoice.organization_id,
                LedgerAccount.is_active.is_(True),
            ))
        }
        if set(accounts) != required:
            raise SalesRuleError("An invoice ledger account is inactive or belongs to another organization.")
        if any(account.currency != invoice.currency for account in accounts.values()):
            raise SalesRuleError("Invoice ledger account currency does not match the invoice.")
        lines = [
            JournalLine(
                account_id=rule.receivable_account_id,
                description=f"Accounts receivable — {invoice.invoice_no}",
                debit_minor=int(invoice.total_minor),
                credit_minor=0,
                currency=invoice.currency,
            ),
            JournalLine(
                account_id=rule.sales_revenue_account_id,
                description=f"Sales revenue — {invoice.invoice_no}",
                debit_minor=0,
                credit_minor=int(invoice.taxable_minor),
                currency=invoice.currency,
            ),
        ]
        if invoice.tax_minor:
            lines.append(JournalLine(
                account_id=rule.tax_payable_account_id,
                description=f"Sales tax — {invoice.invoice_no}",
                debit_minor=0,
                credit_minor=int(invoice.tax_minor),
                currency=invoice.currency,
            ))
        if invoice.freight_minor:
            lines.append(JournalLine(
                account_id=rule.freight_revenue_account_id,
                description=f"Freight revenue — {invoice.invoice_no}",
                debit_minor=0,
                credit_minor=int(invoice.freight_minor),
                currency=invoice.currency,
            ))
        if invoice.commission_minor:
            lines.extend([
                JournalLine(
                    account_id=rule.commission_expense_account_id,
                    description=f"Sales commission expense — {invoice.invoice_no}",
                    debit_minor=int(invoice.commission_minor),
                    credit_minor=0,
                    currency=invoice.currency,
                ),
                JournalLine(
                    account_id=rule.commission_payable_account_id,
                    description=f"Sales commission payable — {invoice.invoice_no}",
                    debit_minor=0,
                    credit_minor=int(invoice.commission_minor),
                    currency=invoice.currency,
                ),
            ])
        validate_journal_lines(lines)
        entry = JournalEntry(
            organization_id=invoice.organization_id,
            branch_id=invoice.branch_id,
            entry_no=f"SI-{invoice.id[:28]}",
            entry_date=invoice.invoice_date,
            description=f"Sales invoice {invoice.invoice_no}",
            status="draft",
            source_type="sales_invoice",
            source_id=invoice.id,
            created_by=created_by,
        )
        db.add(entry)
        db.flush()
        for line in lines:
            line.journal_entry_id = entry.id
            db.add(line)
        entry.status = "posted"
        entry.posted_at = datetime.now(timezone.utc)
        invoice.accounting_journal_entry_id = entry.id
        db.add(AuditEvent(
            organization_id=invoice.organization_id,
            actor_user_id=created_by,
            event_code="sales.invoice.accounting_posted",
            entity_type="sales_invoice",
            entity_id=invoice.id,
            details={
                "invoice_no": invoice.invoice_no,
                "journal_entry_id": entry.id,
                "total_minor": int(invoice.total_minor),
                "commission_minor": int(invoice.commission_minor),
            },
        ))
        return entry.id


def record_customer_receipt(
    *,
    organization_id: str,
    customer_account_id: str,
    amount_minor: int,
    currency: str,
    method: str,
    branch_id: str | None = None,
    reference: str | None = None,
    memo: str | None = None,
    created_by: str | None = None,
) -> str:
    amount = int(amount_minor)
    payment_method = method.strip().lower()
    currency_code = currency.strip().upper()
    if amount <= 0 or payment_method not in {"cash", "bank"} or not currency_code:
        raise SalesRuleError("Receipt amount, currency and cash/bank method must be valid.")
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        organization = db.scalar(select(Organization).where(
            Organization.id == organization_id
        ).with_for_update())
        if organization is None or not organization.is_active:
            raise SalesRuleError("Active organization was not found.")
        customer = db.scalar(select(CustomerAccount).where(
            CustomerAccount.id == customer_account_id,
            CustomerAccount.organization_id == organization_id,
            CustomerAccount.is_active.is_(True),
        ))
        if customer is None:
            raise SalesRuleError("Active customer account was not found.")
        if branch_id:
            from .models import Branch
            branch = db.get(Branch, branch_id)
            if branch is None or branch.organization_id != organization_id:
                raise SalesRuleError("Receipt branch must belong to the organization.")
        sequence = db.scalar(select(SalesDocumentSequence).where(
            SalesDocumentSequence.organization_id == organization_id,
            SalesDocumentSequence.document_type == "receipt",
            SalesDocumentSequence.fiscal_year == now.year,
            SalesDocumentSequence.branch_key == (branch_id or "GLOBAL"),
        ).with_for_update())
        if sequence is None:
            sequence = SalesDocumentSequence(
                organization_id=organization_id,
                document_type="receipt",
                fiscal_year=now.year,
                branch_key=branch_id or "GLOBAL",
                next_number=1,
            )
            db.add(sequence)
            db.flush()
        number = int(sequence.next_number)
        sequence.next_number = number + 1
        receipt = CustomerReceipt(
            organization_id=organization_id,
            branch_id=branch_id,
            customer_account_id=customer_account_id,
            receipt_no=f"{organization.code.upper()}-RCP-{now.year}-{number:06d}",
            receipt_date=now,
            method=payment_method,
            amount_minor=amount,
            currency=currency_code,
            reference=reference,
            memo=memo,
            status="open",
            created_by=created_by,
        )
        db.add(receipt)
        db.flush()
        db.add(AuditEvent(
            organization_id=organization_id,
            actor_user_id=created_by,
            event_code="sales.receipt.recorded",
            entity_type="customer_receipt",
            entity_id=receipt.id,
            details={"receipt_no": receipt.receipt_no, "amount_minor": amount, "currency": currency_code, "method": payment_method},
        ))
        return receipt.id


def allocate_customer_receipt(
    *,
    receipt_id: str,
    invoice_id: str,
    amount_minor: int,
    allocated_by: str | None = None,
    memo: str | None = None,
) -> str:
    """Allocate a cash/bank receipt to one invoice and post its settlement journal atomically."""
    from .finance import validate_journal_lines

    amount = int(amount_minor)
    if amount <= 0:
        raise SalesRuleError("Receipt allocation amount must be positive.")
    with session_scope() as db:
        receipt = db.scalar(select(CustomerReceipt).where(
            CustomerReceipt.id == receipt_id
        ).with_for_update())
        invoice = db.scalar(select(SalesInvoice).where(
            SalesInvoice.id == invoice_id
        ).with_for_update())
        if receipt is None or receipt.status not in {"open", "partially_allocated"}:
            raise SalesRuleError("An open customer receipt was not found.")
        if invoice is None or invoice.status not in {"issued", "partially_paid", "partially_credited"}:
            raise SalesRuleError("Only an issued or partially paid invoice can receive a payment.")
        if receipt.organization_id != invoice.organization_id or receipt.customer_account_id != invoice.customer_account_id:
            raise SalesRuleError("Receipt and invoice must belong to the same organization and customer.")
        if receipt.currency != invoice.currency:
            raise SalesRuleError("Receipt and invoice currencies do not match.")
        existing_pair = db.scalar(select(CustomerReceiptAllocation.id).where(
            CustomerReceiptAllocation.receipt_id == receipt.id,
            CustomerReceiptAllocation.invoice_id == invoice.id,
        ))
        if existing_pair:
            raise SalesRuleError("This receipt is already allocated to this invoice.")
        receipt_allocated = int(db.scalar(select(
            func.coalesce(func.sum(CustomerReceiptAllocation.amount_minor), 0)
        ).where(CustomerReceiptAllocation.receipt_id == receipt.id)) or 0)
        invoice_paid = int(db.scalar(select(
            func.coalesce(func.sum(CustomerReceiptAllocation.amount_minor), 0)
        ).where(CustomerReceiptAllocation.invoice_id == invoice.id)) or 0)
        invoice_credited = int(db.scalar(select(
            func.coalesce(func.sum(SalesReturn.total_minor), 0)
        ).where(
            SalesReturn.invoice_id == invoice.id,
            SalesReturn.status.in_({"accepted_restock", "accepted_quarantine"}),
        )) or 0)
        invoice_outstanding = max(0, int(invoice.total_minor) - invoice_paid - invoice_credited)
        if amount > int(receipt.amount_minor) - receipt_allocated:
            raise SalesRuleError("Allocation exceeds the unallocated receipt balance.")
        if amount > invoice_outstanding:
            raise SalesRuleError("Allocation exceeds the invoice outstanding balance.")
        rule = db.scalar(select(SalesInvoiceAccountingRule).where(
            SalesInvoiceAccountingRule.organization_id == receipt.organization_id,
            SalesInvoiceAccountingRule.is_active.is_(True),
        ))
        if rule is None:
            raise SalesRuleError("Sales receipt accounting is not configured for this organization.")
        if not invoice.accounting_journal_entry_id:
            raise SalesRuleError("Invoice accounting must be posted before allocating customer receipts.")
        invoice_journal = db.get(JournalEntry, invoice.accounting_journal_entry_id)
        receivable_line_id = db.scalar(select(JournalLine.id).where(
            JournalLine.journal_entry_id == invoice.accounting_journal_entry_id,
            JournalLine.account_id == rule.receivable_account_id,
            JournalLine.debit_minor > 0,
        ))
        if invoice_journal is None or invoice_journal.status != "posted" or receivable_line_id is None:
            raise SalesRuleError("Invoice must have a posted receivable journal using the configured receivable account.")
        payment_account_id = rule.cash_account_id if receipt.method == "cash" else rule.bank_account_id
        if not payment_account_id:
            raise SalesRuleError(f"A {receipt.method} account must be configured for customer receipts.")
        accounts = {
            account.id: account
            for account in db.scalars(select(LedgerAccount).where(
                LedgerAccount.id.in_({payment_account_id, rule.receivable_account_id}),
                LedgerAccount.organization_id == receipt.organization_id,
                LedgerAccount.is_active.is_(True),
            ))
        }
        if set(accounts) != {payment_account_id, rule.receivable_account_id}:
            raise SalesRuleError("Receipt settlement accounts must be active and belong to the organization.")
        if any(account.currency != receipt.currency for account in accounts.values()):
            raise SalesRuleError("Receipt settlement account currency does not match the receipt.")
        allocation_id = new_id()
        lines = [
            JournalLine(
                account_id=payment_account_id,
                description=f"Customer receipt {receipt.receipt_no}",
                debit_minor=amount,
                credit_minor=0,
                currency=receipt.currency,
            ),
            JournalLine(
                account_id=rule.receivable_account_id,
                description=f"Settlement of invoice {invoice.invoice_no}",
                debit_minor=0,
                credit_minor=amount,
                currency=receipt.currency,
            ),
        ]
        validate_journal_lines(lines)
        entry = JournalEntry(
            organization_id=receipt.organization_id,
            branch_id=receipt.branch_id,
            entry_no=f"RC-{allocation_id[:28]}",
            entry_date=receipt.receipt_date,
            description=f"Receipt {receipt.receipt_no} allocated to {invoice.invoice_no}",
            status="draft",
            source_type="customer_receipt_allocation",
            source_id=allocation_id,
            created_by=allocated_by,
        )
        db.add(entry)
        db.flush()
        for line in lines:
            line.journal_entry_id = entry.id
            db.add(line)
        entry.status = "posted"
        entry.posted_at = datetime.now(timezone.utc)
        allocation = CustomerReceiptAllocation(
            id=allocation_id,
            receipt_id=receipt.id,
            invoice_id=invoice.id,
            amount_minor=amount,
            journal_entry_id=entry.id,
            allocated_at=datetime.now(timezone.utc),
            allocated_by=allocated_by,
            memo=memo,
        )
        db.add(allocation)
        new_receipt_allocated = receipt_allocated + amount
        receipt.status = "partially_allocated" if new_receipt_allocated < int(receipt.amount_minor) else "allocated"
        invoice_paid += amount
        if invoice_paid + invoice_credited >= int(invoice.total_minor):
            invoice.status = "credited" if invoice_credited >= int(invoice.total_minor) else "paid"
        elif invoice_credited:
            invoice.status = "partially_credited"
        elif invoice_paid:
            invoice.status = "partially_paid"
        else:
            invoice.status = "issued"
        db.add(AuditEvent(
            organization_id=receipt.organization_id,
            actor_user_id=allocated_by,
            event_code="sales.receipt.allocated",
            entity_type="customer_receipt",
            entity_id=receipt.id,
            details={
                "invoice_id": invoice.id,
                "invoice_no": invoice.invoice_no,
                "amount_minor": amount,
                "journal_entry_id": entry.id,
                "invoice_paid_minor": invoice_paid,
            },
        ))
        return allocation.id


def get_customer_receipt_summary(receipt_id: str) -> dict:
    with session_scope() as db:
        receipt = db.get(CustomerReceipt, receipt_id)
        if receipt is None:
            raise SalesRuleError("Customer receipt was not found.")
        allocated = int(db.scalar(select(
            func.coalesce(func.sum(CustomerReceiptAllocation.amount_minor), 0)
        ).where(CustomerReceiptAllocation.receipt_id == receipt.id)) or 0)
        return {
            "receipt_no": receipt.receipt_no,
            "status": receipt.status,
            "amount_minor": int(receipt.amount_minor),
            "allocated_minor": allocated,
            "unallocated_minor": int(receipt.amount_minor) - allocated,
            "currency": receipt.currency,
            "method": receipt.method,
        }


def get_customer_receivables_report(
    *,
    organization_id: str,
    customer_account_id: str | None = None,
    as_of: datetime | None = None,
) -> dict:
    """Return invoice-level open receivables and aging buckets without mixing currencies."""
    cutoff = as_of or datetime.now(timezone.utc)
    paid_subquery = select(
        CustomerReceiptAllocation.invoice_id.label("invoice_id"),
        func.sum(CustomerReceiptAllocation.amount_minor).label("paid_minor"),
    ).group_by(CustomerReceiptAllocation.invoice_id).subquery()
    credit_subquery = select(
        SalesReturn.invoice_id.label("invoice_id"),
        func.sum(SalesReturn.total_minor).label("credited_minor"),
    ).where(
        SalesReturn.status.in_({"accepted_restock", "accepted_quarantine"})
    ).group_by(SalesReturn.invoice_id).subquery()
    statement = select(
        SalesInvoice,
        func.coalesce(paid_subquery.c.paid_minor, 0).label("paid_minor"),
        func.coalesce(credit_subquery.c.credited_minor, 0).label("credited_minor"),
    ).outerjoin(
        paid_subquery, paid_subquery.c.invoice_id == SalesInvoice.id
    ).outerjoin(
        credit_subquery, credit_subquery.c.invoice_id == SalesInvoice.id
    ).where(
        SalesInvoice.organization_id == organization_id,
        SalesInvoice.status.in_({"issued", "partially_paid", "partially_credited"}),
    )
    if customer_account_id:
        statement = statement.where(SalesInvoice.customer_account_id == customer_account_id)
    with session_scope() as db:
        records = list(db.execute(statement.order_by(SalesInvoice.due_date, SalesInvoice.invoice_no)))
        totals: dict[str, dict[str, int]] = {}
        rows = []
        for invoice, paid_value, credited_value in records:
            paid = int(paid_value or 0)
            credited = int(credited_value or 0)
            outstanding = max(0, int(invoice.total_minor) - paid - credited)
            if outstanding == 0:
                continue
            overdue_days = max(0, (cutoff.date() - invoice.due_date.date()).days)
            if overdue_days == 0:
                bucket = "not_due"
            elif overdue_days <= 30:
                bucket = "days_1_30"
            elif overdue_days <= 60:
                bucket = "days_31_60"
            elif overdue_days <= 90:
                bucket = "days_61_90"
            else:
                bucket = "over_90_days"
            currency_totals = totals.setdefault(invoice.currency, {
                "outstanding_minor": 0,
                "not_due": 0,
                "days_1_30": 0,
                "days_31_60": 0,
                "days_61_90": 0,
                "over_90_days": 0,
            })
            currency_totals["outstanding_minor"] += outstanding
            currency_totals[bucket] += outstanding
            rows.append({
                "invoice_id": invoice.id,
                "invoice_no": invoice.invoice_no,
                "customer_account_id": invoice.customer_account_id,
                "customer_name": invoice.customer_name_snapshot,
                "invoice_date": invoice.invoice_date,
                "due_date": invoice.due_date,
                "currency": invoice.currency,
                "total_minor": int(invoice.total_minor),
                "paid_minor": paid,
                "credited_minor": credited,
                "outstanding_minor": outstanding,
                "overdue_days": overdue_days,
                "aging_bucket": bucket,
            })
        return {
            "as_of": cutoff.date().isoformat(),
            "organization_id": organization_id,
            "rows": rows,
            "totals_by_currency": totals,
        }


def receive_sales_return(
    *,
    invoice_id: str,
    location_id: str,
    reason: str,
    lines: list[dict],
    created_by: str | None = None,
) -> str:
    """Receive returned goods into inspection hold; do not release stock or credit the invoice yet."""
    explanation = reason.strip()
    if not explanation or not lines:
        raise SalesRuleError("A return reason and at least one returned line are required.")
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        invoice = db.scalar(select(SalesInvoice).where(
            SalesInvoice.id == invoice_id
        ).with_for_update())
        if invoice is None or invoice.status not in {
            "issued", "partially_paid", "partially_credited", "paid",
        }:
            raise SalesRuleError("Only an issued invoice can be returned.")
        if not invoice.accounting_journal_entry_id:
            raise SalesRuleError("The original invoice accounting must be posted before a return.")
        invoice_journal = db.get(JournalEntry, invoice.accounting_journal_entry_id)
        if invoice_journal is None or invoice_journal.status != "posted":
            raise SalesRuleError("The original invoice journal must be posted before a return.")
        location = db.scalar(select(StockLocation).where(
            StockLocation.id == location_id,
            StockLocation.organization_id == invoice.organization_id,
            StockLocation.is_active.is_(True),
        ).with_for_update())
        if location is None:
            raise SalesRuleError("Return inspection location must be active and belong to the invoice organization.")
        unique_line_ids = [str(item.get("invoice_line_id", "")) for item in lines]
        if len(set(unique_line_ids)) != len(unique_line_ids) or any(not value for value in unique_line_ids):
            raise SalesRuleError("Each invoice line can appear only once in a return request.")
        previous_returns = list(db.scalars(select(SalesReturn).where(
            SalesReturn.invoice_id == invoice.id,
            SalesReturn.status.in_({"inspection_pending", "accepted_restock", "accepted_quarantine"}),
        )))
        previous_subtotal = sum(int(row.subtotal_minor) for row in previous_returns)
        previous_discount = sum(int(row.discount_minor) for row in previous_returns)
        previous_tax = sum(int(row.tax_minor) for row in previous_returns)
        return_lines = []
        subtotal = 0
        for index, item in enumerate(lines, start=1):
            invoice_line_id = str(item["invoice_line_id"])
            quantity = _qty(item["quantity"])
            invoice_line = db.scalar(select(SalesInvoiceLine).where(
                SalesInvoiceLine.id == invoice_line_id,
                SalesInvoiceLine.invoice_id == invoice.id,
            ).with_for_update())
            if invoice_line is None:
                raise SalesRuleError("Returned line does not belong to the selected invoice.")
            prior_qty = sum(
                (Decimal(row.quantity) for row in db.scalars(
                    select(SalesReturnLine).join(
                        SalesReturn, SalesReturn.id == SalesReturnLine.sales_return_id
                    ).where(
                        SalesReturnLine.invoice_line_id == invoice_line.id,
                        SalesReturn.status.in_({"inspection_pending", "accepted_restock", "accepted_quarantine"}),
                    )
                )),
                Decimal("0"),
            )
            remaining_qty = Decimal(invoice_line.quantity) - prior_qty
            if quantity > remaining_qty:
                raise SalesRuleError("Return quantity exceeds the invoiced quantity not previously returned.")
            gross_credit = int(
                (Decimal(int(invoice_line.line_total_minor)) * quantity / Decimal(invoice_line.quantity))
                .quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            )
            subtotal += gross_credit
            return_lines.append((invoice_line, quantity, gross_credit, index))
        if subtotal <= 0:
            raise SalesRuleError("Returned goods must have a positive invoice value.")
        cumulative_subtotal = previous_subtotal + subtotal
        if int(invoice.subtotal_minor) > 0:
            target_discount = int((
                Decimal(int(invoice.discount_minor)) * Decimal(cumulative_subtotal) /
                Decimal(int(invoice.subtotal_minor))
            ).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        else:
            target_discount = previous_discount
        target_discount = min(int(invoice.discount_minor), max(previous_discount, target_discount))
        discount = target_discount - previous_discount
        cumulative_taxable = cumulative_subtotal - target_discount
        target_tax = int((
            Decimal(cumulative_taxable) * Decimal(int(invoice.tax_rate_bps)) / Decimal(10000)
        ).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        target_tax = min(int(invoice.tax_minor), max(previous_tax, target_tax))
        tax = target_tax - previous_tax
        taxable = subtotal - discount
        total = taxable + tax
        if total <= 0:
            raise SalesRuleError("Calculated return credit must be positive.")
        organization = db.scalar(select(Organization).where(
            Organization.id == invoice.organization_id
        ).with_for_update())
        if organization is None or not organization.is_active:
            raise SalesRuleError("Active organization was not found.")
        sequence = db.scalar(select(SalesDocumentSequence).where(
            SalesDocumentSequence.organization_id == invoice.organization_id,
            SalesDocumentSequence.document_type == "return",
            SalesDocumentSequence.fiscal_year == now.year,
            SalesDocumentSequence.branch_key == (invoice.branch_id or "GLOBAL"),
        ).with_for_update())
        if sequence is None:
            sequence = SalesDocumentSequence(
                organization_id=invoice.organization_id,
                document_type="return",
                fiscal_year=now.year,
                branch_key=invoice.branch_id or "GLOBAL",
                next_number=1,
            )
            db.add(sequence)
            db.flush()
        number = int(sequence.next_number)
        sequence.next_number = number + 1
        return_record = SalesReturn(
            organization_id=invoice.organization_id,
            branch_id=invoice.branch_id,
            invoice_id=invoice.id,
            location_id=location_id,
            return_no=f"{organization.code.upper()}-RET-{now.year}-{number:06d}",
            return_date=now,
            reason=explanation,
            status="inspection_pending",
            subtotal_minor=subtotal,
            discount_minor=discount,
            taxable_minor=taxable,
            tax_minor=tax,
            total_minor=total,
            created_by=created_by,
        )
        db.add(return_record)
        db.flush()
        for invoice_line, quantity, gross_credit, index in return_lines:
            lot = InventoryLot(
                organization_id=invoice.organization_id,
                stock_item_id=invoice_line.stock_item_id,
                location_id=location_id,
                lot_code=f"RET-{return_record.id[:8]}-{index:03d}",
                quantity_received=quantity,
                quantity_on_hand=quantity,
                quantity_reserved=Decimal("0"),
                quality_status="inspection_hold",
                received_at=now,
                memo=f"Customer return {return_record.return_no}; awaiting inspection",
            )
            db.add(lot)
            db.flush()
            db.add(SalesReturnLine(
                sales_return_id=return_record.id,
                invoice_line_id=invoice_line.id,
                stock_item_id=invoice_line.stock_item_id,
                inventory_lot_id=lot.id,
                quantity=quantity,
                gross_credit_minor=gross_credit,
            ))
            db.add(InventoryMovement(
                organization_id=invoice.organization_id,
                lot_id=lot.id,
                movement_type="sales_return_receipt",
                quantity_delta=quantity,
                to_location_id=location_id,
                source_type="sales_return",
                source_id=return_record.id,
                occurred_at=now,
                actor_user_id=created_by,
                memo=explanation,
            ))
        db.add(AuditEvent(
            organization_id=invoice.organization_id,
            actor_user_id=created_by,
            event_code="sales.return.received_for_inspection",
            entity_type="sales_return",
            entity_id=return_record.id,
            details={
                "return_no": return_record.return_no,
                "invoice_id": invoice.id,
                "subtotal_minor": subtotal,
                "discount_minor": discount,
                "tax_minor": tax,
                "credit_minor": total,
                "line_count": len(return_lines),
            },
        ))
        return return_record.id


def complete_sales_return_inspection(
    *,
    return_id: str,
    decision: str,
    reason: str,
    inspected_by: str | None = None,
) -> str | None:
    """Accept a return as restock/quarantine and issue a credit note, or reject it."""
    from .finance import validate_journal_lines

    outcome = decision.strip().lower()
    explanation = reason.strip()
    if outcome not in {"restock", "quarantine", "reject"} or not explanation:
        raise SalesRuleError("Inspection decision and reason are required.")
    with session_scope() as db:
        returned = db.scalar(select(SalesReturn).where(
            SalesReturn.id == return_id
        ).with_for_update())
        if returned is None or returned.status != "inspection_pending":
            raise SalesRuleError("Only a return awaiting inspection can be decided.")
        invoice = db.scalar(select(SalesInvoice).where(
            SalesInvoice.id == returned.invoice_id
        ).with_for_update())
        if invoice is None:
            raise SalesRuleError("Original invoice was not found.")
        return_lines = list(db.scalars(select(SalesReturnLine).where(
            SalesReturnLine.sales_return_id == returned.id
        )))
        for line in return_lines:
            lot = db.scalar(select(InventoryLot).where(
                InventoryLot.id == line.inventory_lot_id
            ).with_for_update())
            if lot is None:
                raise SalesRuleError("Returned inventory lot was not found.")
            if outcome == "reject":
                amount = Decimal(line.quantity)
                lot.quantity_on_hand = Decimal(lot.quantity_on_hand) - amount
                db.add(InventoryMovement(
                    organization_id=returned.organization_id,
                    lot_id=lot.id,
                    movement_type="sales_return_rejected",
                    quantity_delta=-amount,
                    from_location_id=lot.location_id,
                    source_type="sales_return",
                    source_id=returned.id,
                    occurred_at=datetime.now(timezone.utc),
                    actor_user_id=inspected_by,
                    memo=explanation,
                ))
            elif outcome == "restock":
                lot.quality_status = "available"
            else:
                lot.quality_status = "inspection_hold"
        returned.inspection_decision = outcome
        returned.inspection_reason = explanation
        returned.inspected_by = inspected_by
        returned.inspected_at = datetime.now(timezone.utc)
        if outcome == "reject":
            returned.status = "rejected"
            db.add(AuditEvent(
                organization_id=returned.organization_id,
                actor_user_id=inspected_by,
                event_code="sales.return.rejected_after_inspection",
                entity_type="sales_return",
                entity_id=returned.id,
                details={"reason": explanation},
            ))
            return None
        rule = db.scalar(select(SalesInvoiceAccountingRule).where(
            SalesInvoiceAccountingRule.organization_id == returned.organization_id,
            SalesInvoiceAccountingRule.is_active.is_(True),
        ))
        if rule is None or not invoice.accounting_journal_entry_id:
            raise SalesRuleError("Invoice accounting must be configured and posted before issuing a credit note.")
        original_journal = db.get(JournalEntry, invoice.accounting_journal_entry_id)
        original_receivable_line = db.scalar(select(JournalLine.id).where(
            JournalLine.journal_entry_id == invoice.accounting_journal_entry_id,
            JournalLine.account_id == rule.receivable_account_id,
            JournalLine.debit_minor > 0,
        ))
        if original_journal is None or original_journal.status != "posted" or original_receivable_line is None:
            raise SalesRuleError("Original invoice journal does not use the configured receivable account.")
        required = {rule.receivable_account_id, rule.sales_revenue_account_id}
        if returned.tax_minor:
            if not rule.tax_payable_account_id:
                raise SalesRuleError("A tax payable account is required to issue this credit note.")
            required.add(rule.tax_payable_account_id)
        accounts = {
            account.id: account
            for account in db.scalars(select(LedgerAccount).where(
                LedgerAccount.id.in_(required),
                LedgerAccount.organization_id == returned.organization_id,
                LedgerAccount.is_active.is_(True),
            ))
        }
        if set(accounts) != required or any(account.currency != invoice.currency for account in accounts.values()):
            raise SalesRuleError("Credit note accounts must be active, organization-scoped and in the invoice currency.")
        journal_lines = [
            JournalLine(
                account_id=rule.sales_revenue_account_id,
                description=f"Sales return {returned.return_no}",
                debit_minor=int(returned.taxable_minor),
                credit_minor=0,
                currency=invoice.currency,
            ),
            JournalLine(
                account_id=rule.receivable_account_id,
                description=f"Credit note for {invoice.invoice_no}",
                debit_minor=0,
                credit_minor=int(returned.total_minor),
                currency=invoice.currency,
            ),
        ]
        if returned.tax_minor:
            journal_lines.append(JournalLine(
                account_id=rule.tax_payable_account_id,
                description=f"Tax reversal for {returned.return_no}",
                debit_minor=int(returned.tax_minor),
                credit_minor=0,
                currency=invoice.currency,
            ))
        validate_journal_lines(journal_lines)
        entry = JournalEntry(
            organization_id=returned.organization_id,
            branch_id=returned.branch_id,
            entry_no=f"SR-{returned.id[:28]}",
            entry_date=returned.return_date,
            description=f"Sales return credit note {returned.return_no}",
            status="draft",
            source_type="sales_return",
            source_id=returned.id,
            created_by=inspected_by,
        )
        db.add(entry)
        db.flush()
        for line in journal_lines:
            line.journal_entry_id = entry.id
            db.add(line)
        entry.status = "posted"
        entry.posted_at = datetime.now(timezone.utc)
        returned.credit_journal_entry_id = entry.id
        returned.status = "accepted_restock" if outcome == "restock" else "accepted_quarantine"
        db.flush()
        paid = int(db.scalar(select(
            func.coalesce(func.sum(CustomerReceiptAllocation.amount_minor), 0)
        ).where(CustomerReceiptAllocation.invoice_id == invoice.id)) or 0)
        credited = int(db.scalar(select(
            func.coalesce(func.sum(SalesReturn.total_minor), 0)
        ).where(
            SalesReturn.invoice_id == invoice.id,
            SalesReturn.status.in_({"accepted_restock", "accepted_quarantine"}),
        )) or 0)
        if paid + credited >= int(invoice.total_minor):
            invoice.status = "credited" if credited >= int(invoice.total_minor) else "paid"
        else:
            invoice.status = "partially_credited"
        db.add(AuditEvent(
            organization_id=returned.organization_id,
            actor_user_id=inspected_by,
            event_code="sales.return.credit_note_issued",
            entity_type="sales_return",
            entity_id=returned.id,
            details={
                "return_no": returned.return_no,
                "invoice_id": invoice.id,
                "credit_minor": int(returned.total_minor),
                "journal_entry_id": entry.id,
                "inspection_decision": outcome,
            },
        ))
        return entry.id
