"""PostgreSQL concurrency/idempotency checks for received-check supplier transfer."""
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier

from sqlalchemy import func, select
from sana_core.db import session_scope
from sana_core.finance import allocate_received_check
from sana_core.models import (
    JournalEntry, LedgerAccount, Organization, Person, SupplierAccount,
    SupplierAccountingRule, SupplierBill, SupplierPayment,
    TreasuryCheckAllocation, TreasuryCheckAllocationReversal, TreasuryCheckTransfer,
)
from sana_core.treasury import (
    acknowledge_supplier_check_transfer, create_supplier_check_transfer,
    receive_check, record_supplier_check_transfer_bounce,
)


def _race_two(call):
    barrier = Barrier(2)
    def invoke():
        barrier.wait(timeout=10)
        try:
            return call()
        except Exception as exc:
            return exc
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(invoke) for _ in range(2)]
        return [future.result(timeout=30) for future in futures]


def main():
    suffix = uuid.uuid4().hex[:10]
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        org = Organization(
            code=f"RACE-{suffix}", legal_name="Transfer concurrency test",
            display_name="Transfer concurrency test",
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
            subtotal_minor=12000, tax_minor=0, total_minor=12000, status="posted",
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
            organization_id=org.id,
            accounts_payable_account_id=payable.id,
            purchase_expense_account_id=expense.id,
            received_check_account_id=check_asset.id,
            is_active=True,
        ))
        org_id, supplier_id, bill_id = org.id, supplier.id, bill.id

    check_id = receive_check(
        organization_id=org_id, check_number=f"RACE-CHECK-{suffix}",
        amount_minor=12000, due_date=now + timedelta(days=10),
    )
    allocate_received_check(check_id, "supplier_bill", bill_id, 12000)

    create_results = _race_two(lambda: create_supplier_check_transfer(
        check_id=check_id, supplier_account_id=supplier_id,
    ))
    transfer_ids = [value for value in create_results if isinstance(value, str)]
    failures = [value for value in create_results if isinstance(value, Exception)]
    if len(transfer_ids) != 1 or len(failures) != 1:
        raise AssertionError(f"Concurrent transfer creation must have one winner; got {create_results!r}")
    transfer_id = transfer_ids[0]

    ack_results = _race_two(lambda: acknowledge_supplier_check_transfer(transfer_id=transfer_id))
    if any(value != transfer_id for value in ack_results):
        raise AssertionError(f"Concurrent acknowledgments were not idempotent: {ack_results!r}")
    with session_scope() as db:
        payment_count = db.scalar(select(func.count()).select_from(SupplierPayment).where(
            SupplierPayment.treasury_check_id == check_id
        ))
        settlement_count = db.scalar(select(func.count()).select_from(JournalEntry).where(
            JournalEntry.source_type == "treasury_check_transfer",
            JournalEntry.source_id == transfer_id,
        ))
    if payment_count != 1 or settlement_count != 1:
        raise AssertionError("Concurrent acknowledgment created duplicate payment or settlement journal.")

    bounce_results = _race_two(lambda: record_supplier_check_transfer_bounce(
        transfer_id=transfer_id, memo="Concurrent bank return",
    ))
    if any(value != transfer_id for value in bounce_results):
        raise AssertionError(f"Concurrent bounce notifications were not idempotent: {bounce_results!r}")
    with session_scope() as db:
        transfer = db.get(TreasuryCheckTransfer, transfer_id)
        reversal_count = db.scalar(select(func.count()).select_from(JournalEntry).where(
            JournalEntry.source_type == "treasury_check_transfer_bounce",
            JournalEntry.source_id == transfer_id,
        ))
        allocation_reversal_count = db.scalar(
            select(func.count()).select_from(TreasuryCheckAllocationReversal)
            .join(TreasuryCheckAllocation,
                  TreasuryCheckAllocation.id == TreasuryCheckAllocationReversal.allocation_id)
            .where(TreasuryCheckAllocation.check_id == check_id)
        )
        if transfer.status != "bounced" or reversal_count != 1 or allocation_reversal_count != 1:
            raise AssertionError("Concurrent bounce created duplicate or incomplete reversal state.")
    print("PostgreSQL concurrent transfer creation, acknowledgment and bounce idempotency: passed")


if __name__ == "__main__":
    main()
