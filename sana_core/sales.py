"""CRM, customer pricing and inventory-backed sales order services."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from datetime import datetime, timezone
from sqlalchemy import func, select
from .db import session_scope
from .models import (
    AuditEvent, CustomerAccount, InventoryLot, InventoryReservation, JournalEntry, JournalLine,
    LedgerAccount, Organization, Person, PriceList, PriceListItem, SalesDocumentSequence,
    SalesInvoice, SalesInvoiceAccountingRule, SalesInvoiceLine, SalesOrder, SalesOrderLine,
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





def _credit_position(db, order: SalesOrder, customer: CustomerAccount) -> dict:
    active_statuses = {"confirmed", "processing", "partially_delivered"}
    exposure = int(db.scalar(select(
        func.coalesce(func.sum(SalesOrder.total_minor), 0)
    ).where(
        SalesOrder.organization_id == order.organization_id,
        SalesOrder.customer_account_id == customer.id,
        SalesOrder.currency == customer.credit_currency,
        SalesOrder.status.in_(active_statuses),
        SalesOrder.id != order.id,
    )) or 0)
    same_currency = order.currency == customer.credit_currency
    order_total = int(order.total_minor)
    projected = exposure + order_total if same_currency else None
    limit = int(customer.credit_limit_minor)
    requires_approval = bool(
        customer.credit_control_enabled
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
        exposure = int(db.scalar(select(
            func.coalesce(func.sum(SalesOrder.total_minor), 0)
        ).where(
            SalesOrder.organization_id == customer.organization_id,
            SalesOrder.customer_account_id == customer.id,
            SalesOrder.currency == customer.credit_currency,
            SalesOrder.status.in_({"confirmed", "processing", "partially_delivered"}),
        )) or 0)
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
        return {
            "id": invoice.id,
            "invoice_no": invoice.invoice_no,
            "status": invoice.status,
            "invoice_date": invoice.invoice_date,
            "customer_name": invoice.customer_name_snapshot,
            "currency": invoice.currency,
            "subtotal_minor": int(invoice.subtotal_minor),
            "discount_minor": int(invoice.discount_minor),
            "taxable_minor": int(invoice.taxable_minor),
            "tax_rate_bps": int(invoice.tax_rate_bps),
            "tax_minor": int(invoice.tax_minor),
            "freight_minor": int(invoice.freight_minor),
            "total_minor": int(invoice.total_minor),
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
    }
    with session_scope() as db:
        accounts = list(db.scalars(select(LedgerAccount).where(
            LedgerAccount.id.in_(ids),
            LedgerAccount.organization_id == organization_id,
            LedgerAccount.is_active.is_(True),
        )))
        if {account.id for account in accounts} != ids:
            raise SalesRuleError("Every invoice ledger account must be active and belong to this organization.")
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
