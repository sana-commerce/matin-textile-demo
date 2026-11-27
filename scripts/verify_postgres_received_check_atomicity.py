"""Prove PostgreSQL transaction rollback for a mid-acknowledgment failure."""
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text
from sana_core.db import session_scope
from sana_core.finance import allocate_received_check
from sana_core.models import (
    JournalEntry, LedgerAccount, Organization, Person, SupplierAccount,
    SupplierAccountingRule, SupplierBill, SupplierPayment, TreasuryCheckTransfer,
)
from sana_core.treasury import (
    acknowledge_supplier_check_transfer, create_supplier_check_transfer, receive_check,
)


TRIGGER = "sana_test_fail_ack_event"
FUNCTION = "sana_test_fail_ack_event_fn"


def main():
    suffix = uuid.uuid4().hex[:10]
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        org = Organization(
            code=f"ROLL-{suffix}", legal_name="Acknowledgment rollback test",
            display_name="Acknowledgment rollback test",
        )
        person = Person(person_type="company", display_name=f"Supplier {suffix}")
        db.add_all([org, person])
        db.flush()
        supplier = SupplierAccount(
            organization_id=org.id, person_id=person.id,
            account_code=f"SUP-{suffix}", currency="IRR", is_active=True,
        )
        db.add(supplier)
        db.flush()
        bill = SupplierBill(
            organization_id=org.id, supplier_account_id=supplier.id,
            supplier_invoice_no=f"ROLL-BILL-{suffix}", invoice_date=now,
            due_date=now + timedelta(days=15), currency="IRR",
            subtotal_minor=15000, tax_minor=0, total_minor=15000, status="posted",
        )
        payable = LedgerAccount(
            organization_id=org.id, code=f"AP-{suffix}", title="Payable",
            account_type="liability", currency="IRR", is_active=True,
        )
        check_asset = LedgerAccount(
            organization_id=org.id, code=f"RC-{suffix}", title="Received checks",
            account_type="asset", currency="IRR", is_active=True,
        )
        expense = LedgerAccount(
            organization_id=org.id, code=f"EX-{suffix}", title="Expense",
            account_type="expense", currency="IRR", is_active=True,
        )
        db.add_all([bill, payable, check_asset, expense])
        db.flush()
        db.add(SupplierAccountingRule(
            organization_id=org.id, accounts_payable_account_id=payable.id,
            purchase_expense_account_id=expense.id,
            received_check_account_id=check_asset.id, is_active=True,
        ))
        org_id, supplier_id, bill_id = org.id, supplier.id, bill.id

    check_id = receive_check(
        organization_id=org_id, check_number=f"ROLL-CHECK-{suffix}",
        amount_minor=15000, due_date=now + timedelta(days=7),
    )
    allocate_received_check(check_id, "supplier_bill", bill_id, 15000)
    transfer_id = create_supplier_check_transfer(
        check_id=check_id, supplier_account_id=supplier_id,
    )

    # Fail after payment + journal rows have been staged, at the final event insert.
    with session_scope() as db:
        db.execute(text(f"""
            CREATE OR REPLACE FUNCTION {FUNCTION}() RETURNS trigger AS $$
            BEGIN
                IF NEW.event_code = 'acknowledged' THEN
                    RAISE EXCEPTION 'injected acknowledgment event failure';
                END IF;
                RETURN NEW;
            END;
            $$ LANGUAGE plpgsql
        """))
        db.execute(text(f"""
            CREATE TRIGGER {TRIGGER}
            BEFORE INSERT ON treasury_check_transfer_events
            FOR EACH ROW EXECUTE FUNCTION {FUNCTION}()
        """))

    failed = False
    try:
        acknowledge_supplier_check_transfer(
            transfer_id=transfer_id, evidence_reference=f"ROLL-ACK-{suffix}",
        )
    except Exception as exc:
        if "injected acknowledgment event failure" not in str(exc):
            raise
        failed = True
    if not failed:
        raise AssertionError("Injected database failure did not abort acknowledgment.")

    with session_scope() as db:
        transfer = db.get(TreasuryCheckTransfer, transfer_id)
        payment_count = db.scalar(select(func.count()).select_from(SupplierPayment).where(
            SupplierPayment.treasury_check_id == check_id
        ))
        journal_count = db.scalar(select(func.count()).select_from(JournalEntry).where(
            JournalEntry.source_type == "treasury_check_transfer",
            JournalEntry.source_id == transfer_id,
        ))
        if transfer.status != "delivered" or transfer.supplier_payment_id is not None:
            raise AssertionError("Transfer state was not rolled back after injected failure.")
        if payment_count != 0 or journal_count != 0:
            raise AssertionError("Partial payment or journal rows survived transaction rollback.")

    with session_scope() as db:
        db.execute(text(f"DROP TRIGGER {TRIGGER} ON treasury_check_transfer_events"))
        db.execute(text(f"DROP FUNCTION {FUNCTION}()"))

    acknowledge_supplier_check_transfer(
        transfer_id=transfer_id, evidence_reference=f"ROLL-ACK-RETRY-{suffix}",
    )
    with session_scope() as db:
        transfer = db.get(TreasuryCheckTransfer, transfer_id)
        payment_count = db.scalar(select(func.count()).select_from(SupplierPayment).where(
            SupplierPayment.treasury_check_id == check_id
        ))
        journal_count = db.scalar(select(func.count()).select_from(JournalEntry).where(
            JournalEntry.source_type == "treasury_check_transfer",
            JournalEntry.source_id == transfer_id,
        ))
        if transfer.status != "acknowledged" or payment_count != 1 or journal_count != 1:
            raise AssertionError("Acknowledgment retry after rollback did not complete exactly once.")
    print("PostgreSQL mid-transaction failure rollback and clean retry: passed")


if __name__ == "__main__":
    main()
