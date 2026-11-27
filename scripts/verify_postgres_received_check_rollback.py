"""PostgreSQL injected-failure rollback checks for supplier check settlement."""
import os
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, func, select, text
from sana_core.db import session_scope
from sana_core.finance import allocate_received_check
from sana_core.models import (
    JournalEntry, LedgerAccount, Organization, Person, SupplierAccount,
    SupplierAccountingRule, SupplierBill, SupplierPayment,
    TreasuryCheck, TreasuryCheckAllocation, TreasuryCheckAllocationReversal,
    TreasuryCheckTransfer,
)
from sana_core.treasury import (
    acknowledge_supplier_check_transfer, create_supplier_check_transfer,
    receive_check, record_supplier_check_transfer_bounce,
)


def _install_failure_trigger(engine, suffix, source_type, source_id):
    function_name = f"test_fail_{suffix}"
    trigger_name = f"test_fail_trigger_{suffix}"
    function_ddl = f"""
    CREATE FUNCTION {function_name}() RETURNS trigger AS $$
    BEGIN
        IF NEW.source_type = '{source_type}' AND NEW.source_id = '{source_id}' THEN
            RAISE EXCEPTION 'Injected SANA integration failure for rollback test';
        END IF;
        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql
    """
    trigger_ddl = f"""
    CREATE TRIGGER {trigger_name}
    BEFORE INSERT ON journal_entries
    FOR EACH ROW EXECUTE FUNCTION {function_name}()
    """
    with engine.begin() as conn:
        conn.exec_driver_sql(function_ddl)
        conn.exec_driver_sql(trigger_ddl)


def _drop_failure_trigger(engine, suffix):
    with engine.begin() as conn:
        conn.execute(text(f"DROP TRIGGER IF EXISTS test_fail_trigger_{suffix} ON journal_entries"))
        conn.execute(text(f"DROP FUNCTION IF EXISTS test_fail_{suffix}()"))


def main():
    suffix = uuid.uuid4().hex[:10]
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        org = Organization(
            code=f"ROLL-{suffix}", legal_name="Transfer rollback test",
            display_name="Transfer rollback test",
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
            supplier_invoice_no=f"BILL-{suffix}", invoice_date=now,
            due_date=now + timedelta(days=20), currency="IRR",
            subtotal_minor=9000, tax_minor=0, total_minor=9000, status="posted",
        )
        payable = LedgerAccount(
            organization_id=org.id, code=f"AP-{suffix}", title="Payable",
            account_type="liability", currency="IRR", is_active=True,
        )
        received_asset = LedgerAccount(
            organization_id=org.id, code=f"RC-{suffix}", title="Received checks",
            account_type="asset", currency="IRR", is_active=True,
        )
        expense = LedgerAccount(
            organization_id=org.id, code=f"EX-{suffix}", title="Expense",
            account_type="expense", currency="IRR", is_active=True,
        )
        db.add_all([bill, payable, received_asset, expense])
        db.flush()
        db.add(SupplierAccountingRule(
            organization_id=org.id,
            accounts_payable_account_id=payable.id,
            purchase_expense_account_id=expense.id,
            received_check_account_id=received_asset.id,
            is_active=True,
        ))
        org_id, supplier_id, bill_id = org.id, supplier.id, bill.id

    check_id = receive_check(
        organization_id=org_id, check_number=f"ROLL-CHECK-{suffix}",
        amount_minor=9000, due_date=now + timedelta(days=10),
    )
    allocate_received_check(check_id, "supplier_bill", bill_id, 9000)
    transfer_id = create_supplier_check_transfer(
        check_id=check_id, supplier_account_id=supplier_id,
    )
    engine = create_engine(os.environ["SANA_DATABASE_URL"], pool_pre_ping=True)
    ack_suffix = f"ack{suffix}"
    try:
        _install_failure_trigger(engine, ack_suffix, "treasury_check_transfer", transfer_id)
        try:
            acknowledge_supplier_check_transfer(transfer_id=transfer_id)
        except Exception as exc:
            if "Injected SANA integration failure for rollback test" not in str(exc):
                raise AssertionError("Acknowledgment failed for a reason other than the injected database fault.") from exc
        else:
            raise AssertionError("Injected acknowledgment journal failure was not raised.")
    finally:
        _drop_failure_trigger(engine, ack_suffix)
    with session_scope() as db:
        transfer = db.get(TreasuryCheckTransfer, transfer_id)
        payment_count = db.scalar(select(func.count()).select_from(SupplierPayment).where(
            SupplierPayment.treasury_check_id == check_id
        ))
        journal_count = db.scalar(select(func.count()).select_from(JournalEntry).where(
            JournalEntry.source_type == "treasury_check_transfer",
            JournalEntry.source_id == transfer_id,
        ))
        if transfer.status != "delivered" or payment_count != 0 or journal_count != 0:
            raise AssertionError("Failed acknowledgment left partial payment, journal or transfer state.")

    acknowledge_supplier_check_transfer(transfer_id=transfer_id)
    bounce_suffix = f"bce{suffix}"
    try:
        _install_failure_trigger(engine, bounce_suffix, "treasury_check_transfer_bounce", transfer_id)
        try:
            record_supplier_check_transfer_bounce(transfer_id=transfer_id)
        except Exception as exc:
            if "Injected SANA integration failure for rollback test" not in str(exc):
                raise AssertionError("Bounce failed for a reason other than the injected database fault.") from exc
        else:
            raise AssertionError("Injected bounce reversal failure was not raised.")
    finally:
        _drop_failure_trigger(engine, bounce_suffix)
    with session_scope() as db:
        transfer = db.get(TreasuryCheckTransfer, transfer_id)
        check = db.get(TreasuryCheck, check_id)
        payment = db.scalar(select(SupplierPayment).where(
            SupplierPayment.treasury_check_id == check_id
        ))
        reversal_count = db.scalar(select(func.count()).select_from(JournalEntry).where(
            JournalEntry.source_type == "treasury_check_transfer_bounce",
            JournalEntry.source_id == transfer_id,
        ))
        allocation_reversals = db.scalar(
            select(func.count()).select_from(TreasuryCheckAllocationReversal)
            .join(TreasuryCheckAllocation,
                  TreasuryCheckAllocation.id == TreasuryCheckAllocationReversal.allocation_id)
            .where(TreasuryCheckAllocation.check_id == check_id)
        )
        if transfer.status != "acknowledged" or check.status != "endorsed":
            raise AssertionError("Failed bounce left transfer/check status partially changed.")
        if payment.status != "posted" or reversal_count != 0 or allocation_reversals != 0:
            raise AssertionError("Failed bounce left a partial payment reversal or allocation release.")

    record_supplier_check_transfer_bounce(transfer_id=transfer_id)
    with session_scope() as db:
        transfer = db.get(TreasuryCheckTransfer, transfer_id)
        payment = db.scalar(select(SupplierPayment).where(
            SupplierPayment.treasury_check_id == check_id
        ))
        if transfer.status != "bounced" or payment.status != "reversed":
            raise AssertionError("Successful retry after injected failure did not complete the bounce.")
    engine.dispose()
    print("PostgreSQL injected-failure atomic rollback for acknowledgment and bounce: passed")


if __name__ == "__main__":
    main()
