"""PostgreSQL end-to-end integration across sales, purchasing, treasury and GL."""
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sana_core.db import session_scope
from sana_core.models import (
    CustomerAccount, CustomerReceiptAllocation, JournalEntry, JournalLine,
    LedgerAccount, Organization, Person, PurchaseOrderLine, PurchaseReceiptLine,
    SalesInvoice, StockItem, StockLocation, SupplierAccount,
    SupplierAccountingRule, SupplierBill, TreasuryCheck, TreasuryCheckTransfer,
)
from sana_core.purchasing import create_purchase_order, receive_purchase_order, inspect_purchase_receipt
from sana_core.payables import create_supplier_bill, post_supplier_bill
from sana_core.sales import (
    add_sales_order_line, allocate_customer_receipt, confirm_sales_order,
    configure_sales_invoice_accounting, create_sales_order, issue_sales_invoice,
    post_sales_invoice_journal, record_customer_receipt,
)
from sana_core.finance import allocate_received_check
from sana_core.treasury import (
    acknowledge_supplier_check_transfer, create_supplier_check_transfer,
    receive_check, record_supplier_check_transfer_clear,
)


def main():
    suffix = uuid.uuid4().hex[:10]
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        org = Organization(
            code=f"XENG-{suffix}", legal_name="SANA cross-engine PG test",
            display_name="SANA cross-engine PG test",
        )
        supplier_person = Person(person_type="company", display_name=f"Mill {suffix}")
        customer_person = Person(person_type="company", display_name=f"Garment maker {suffix}")
        db.add_all([org, supplier_person, customer_person])
        db.flush()
        supplier = SupplierAccount(
            organization_id=org.id, person_id=supplier_person.id,
            account_code=f"SUP-{suffix}", currency="IRR", is_active=True,
            payment_terms_days=30,
        )
        customer = CustomerAccount(
            organization_id=org.id, person_id=customer_person.id,
            account_code=f"CUS-{suffix}", credit_limit_minor=0,
            credit_currency="IRR", credit_control_enabled=False, is_active=True,
        )
        stock = StockItem(
            organization_id=org.id, sku=f"FAB-{suffix}",
            title="Grey suiting fabric", base_unit="meter", is_active=True,
        )
        location = StockLocation(
            organization_id=org.id, code=f"WH-{suffix}",
            name="Main warehouse", is_active=True,
        )
        db.add_all([supplier, customer, stock, location])
        db.flush()
        account_ids = {}
        for code, title, kind in [
            ("AP", "Supplier payable", "liability"),
            ("PUR", "Purchase expense", "expense"),
            ("RC", "Received checks", "asset"),
            ("AR", "Customer receivable", "asset"),
            ("REV", "Sales revenue", "revenue"),
            ("CASH", "Cash", "asset"),
        ]:
            account = LedgerAccount(
                organization_id=org.id, code=f"{code}-{suffix}",
                title=title, account_type=kind, currency="IRR", is_active=True,
            )
            db.add(account)
            db.flush()
            account_ids[code] = account.id
        db.add(SupplierAccountingRule(
            organization_id=org.id,
            accounts_payable_account_id=account_ids["AP"],
            purchase_expense_account_id=account_ids["PUR"],
            received_check_account_id=account_ids["RC"],
            is_active=True,
        ))
        org_id, supplier_id, customer_id = org.id, supplier.id, customer.id
        supplier_person_id, stock_id, location_id = supplier_person.id, stock.id, location.id

    # Purchase order, receipt and quality acceptance.
    po_id = create_purchase_order(
        organization_id=org_id, supplier_account_id=supplier_id,
        order_no=f"PO-{suffix}",
        lines=[{"stock_item_id": stock_id, "quantity": "10", "unit_price_minor": 1000}],
    )
    with session_scope() as db:
        po_line_id = db.scalar(select(PurchaseOrderLine.id).where(
            PurchaseOrderLine.purchase_order_id == po_id
        ))
    receipt_id = receive_purchase_order(
        purchase_order_id=po_id, location_id=location_id,
        receipt_no=f"GRN-{suffix}",
        lines=[{"purchase_order_line_id": po_line_id, "quantity": "10", "lot_code": f"ROLL-{suffix}"}],
    )
    with session_scope() as db:
        receipt_line_id = db.scalar(select(PurchaseReceiptLine.id).where(
            PurchaseReceiptLine.receipt_id == receipt_id
        ))
    inspect_purchase_receipt(
        receipt_id=receipt_id,
        decisions=[{"receipt_line_id": receipt_line_id, "outcome": "accepted"}],
        memo="PostgreSQL cross-engine acceptance",
    )
    bill_id = create_supplier_bill(
        organization_id=org_id, supplier_account_id=supplier_id,
        supplier_invoice_no=f"SUP-INV-{suffix}", invoice_date=now,
        purchase_order_id=po_id,
        lines=[{"description": "10 meters grey suiting fabric", "quantity": "10",
                "unit_price_minor": 1000, "purchase_order_line_id": po_line_id}],
    )
    purchase_journal_id = post_supplier_bill(bill_id)

    # Sales order, invoice and cash receipt.
    configure_sales_invoice_accounting(
        organization_id=org_id,
        receivable_account_id=account_ids["AR"],
        sales_revenue_account_id=account_ids["REV"],
        cash_account_id=account_ids["CASH"],
    )
    order_id = create_sales_order(
        organization_id=org_id, customer_account_id=customer_id,
        order_no=f"SO-{suffix}", currency="IRR",
    )
    add_sales_order_line(
        order_id=order_id, stock_item_id=stock_id,
        quantity="2", unit_price_minor=3000,
    )
    confirm_sales_order(order_id=order_id)
    invoice_id = issue_sales_invoice(order_id=order_id)
    sales_journal_id = post_sales_invoice_journal(invoice_id=invoice_id)
    receipt_payment_id = record_customer_receipt(
        organization_id=org_id, customer_account_id=customer_id,
        amount_minor=6000, currency="IRR", method="cash",
        reference=f"CASH-{suffix}",
    )
    allocate_customer_receipt(
        receipt_id=receipt_payment_id, invoice_id=invoice_id, amount_minor=6000,
    )

    # Customer-originated check remains in treasury custody until later allocated.
    check_id = receive_check(
        organization_id=org_id, check_number=f"CHECK-{suffix}",
        amount_minor=10000, due_date=now + timedelta(days=10),
        received_from_person_id=supplier_person_id,
    )
    allocate_received_check(check_id, "supplier_bill", bill_id, 10000)
    transfer_id = create_supplier_check_transfer(
        check_id=check_id, supplier_account_id=supplier_id,
        evidence_reference=f"DELIVERY-{suffix}",
    )
    acknowledge_supplier_check_transfer(
        transfer_id=transfer_id, evidence_reference=f"ACK-{suffix}",
    )
    record_supplier_check_transfer_clear(
        transfer_id=transfer_id, evidence_reference=f"BANK-{suffix}",
    )

    with session_scope() as db:
        bill = db.get(SupplierBill, bill_id)
        invoice = db.get(SalesInvoice, invoice_id)
        check = db.get(TreasuryCheck, check_id)
        transfer = db.get(TreasuryCheckTransfer, transfer_id)
        purchase_entry = db.get(JournalEntry, purchase_journal_id)
        sales_entry = db.get(JournalEntry, sales_journal_id)
        transfer_entry = db.get(JournalEntry, transfer.settlement_journal_entry_id)
        allocation = db.scalar(select(CustomerReceiptAllocation).where(
            CustomerReceiptAllocation.receipt_id == receipt_payment_id
        ))
        receipt_entry = db.get(JournalEntry, allocation.journal_entry_id)
        if bill.status != "posted" or bill.accounting_journal_entry_id != purchase_journal_id:
            raise AssertionError("Purchase bill and its journal did not post.")
        if invoice.status != "paid":
            raise AssertionError("Sales invoice was not fully settled by the customer receipt.")
        if check.status != "cleared" or transfer.status != "cleared":
            raise AssertionError("Received check did not clear after supplier acknowledgment.")
        for entry in (purchase_entry, sales_entry, receipt_entry, transfer_entry):
            if entry is None or entry.status != "posted":
                raise AssertionError("A cross-engine journal entry is missing or not posted.")
            lines = list(db.scalars(select(JournalLine).where(
                JournalLine.journal_entry_id == entry.id
            )))
            if sum(line.debit_minor for line in lines) != sum(line.credit_minor for line in lines):
                raise AssertionError(f"Journal {entry.entry_no} is not balanced.")
    print("PostgreSQL sales, purchasing, treasury and general-ledger integration: passed")


if __name__ == "__main__":
    main()
