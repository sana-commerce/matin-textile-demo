"""PostgreSQL integration check for received-check supplier settlement lifecycle."""
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sana_core.db import session_scope
from sana_core.finance import allocate_received_check
from sana_core.models import (
    JournalEntry, JournalLine, LedgerAccount, Organization, Person,
    SupplierAccount, SupplierAccountingRule, SupplierBill, SupplierPayment,
    TreasuryCheck, TreasuryCheckAllocationReversal, TreasuryCheckTransfer,
)
from sana_core.treasury import (
    acknowledge_supplier_check_transfer, create_supplier_check_transfer,
    receive_check, record_supplier_check_transfer_bounce,
    record_supplier_check_transfer_clear,
)


def main():
    suffix = uuid.uuid4().hex[:10]
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        org = Organization(
            code=f"RCI-{suffix}", legal_name="Received check PG integration",
            display_name="Received check PG integration",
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
        bills = [
            SupplierBill(
                organization_id=org.id, supplier_account_id=supplier.id,
                supplier_invoice_no=f"PG-BILL-{suffix}-{n}",
                invoice_date=now, due_date=now + timedelta(days=30),
                currency="IRR", subtotal_minor=10000, tax_minor=0,
                total_minor=10000, status="posted",
            )
            for n in (1, 2)
        ]
        payable = LedgerAccount(
            organization_id=org.id, code=f"AP-{suffix}", title="Accounts payable",
            account_type="liability", currency="IRR", is_active=True,
        )
        received_asset = LedgerAccount(
            organization_id=org.id, code=f"RC-{suffix}", title="Received checks",
            account_type="asset", currency="IRR", is_active=True,
        )
        expense = LedgerAccount(
            organization_id=org.id, code=f"EX-{suffix}", title="Purchases",
            account_type="expense", currency="IRR", is_active=True,
        )
        db.add_all([*bills, payable, received_asset, expense])
        db.flush()
        db.add(SupplierAccountingRule(
            organization_id=org.id,
            accounts_payable_account_id=payable.id,
            purchase_expense_account_id=expense.id,
            received_check_account_id=received_asset.id,
            is_active=True,
        ))
        org_id, supplier_id = org.id, supplier.id
        bill_ids = [bill.id for bill in bills]
    # First check: delivery -> acknowledgment -> bank clearance.
    cleared_check = receive_check(
        organization_id=org_id, check_number=f"PG-CLEAR-{suffix}",
        amount_minor=10000, due_date=now + timedelta(days=10),
    )
    allocate_received_check(cleared_check, "supplier_bill", bill_ids[0], 10000)
    cleared_transfer = create_supplier_check_transfer(
        check_id=cleared_check, supplier_account_id=supplier_id,
        evidence_reference=f"DELIVERY-CLEAR-{suffix}",
    )
    acknowledge_supplier_check_transfer(
        transfer_id=cleared_transfer,
        evidence_reference=f"ACK-CLEAR-{suffix}",
    )
    acknowledge_supplier_check_transfer(transfer_id=cleared_transfer)
    record_supplier_check_transfer_clear(
        transfer_id=cleared_transfer,
        evidence_reference=f"BANK-CLEAR-{suffix}",
    )
    record_supplier_check_transfer_clear(transfer_id=cleared_transfer)

    # Second check: delivery -> acknowledgment -> bank bounce -> reversing journal.
    bounced_check = receive_check(
        organization_id=org_id, check_number=f"PG-BOUNCE-{suffix}",
        amount_minor=10000, due_date=now + timedelta(days=10),
    )
    allocate_received_check(bounced_check, "supplier_bill", bill_ids[1], 10000)
    bounced_transfer = create_supplier_check_transfer(
        check_id=bounced_check, supplier_account_id=supplier_id,
        evidence_reference=f"DELIVERY-BOUNCE-{suffix}",
    )
    acknowledge_supplier_check_transfer(
        transfer_id=bounced_transfer,
        evidence_reference=f"ACK-BOUNCE-{suffix}",
    )
    record_supplier_check_transfer_bounce(
        transfer_id=bounced_transfer,
        evidence_reference=f"BANK-BOUNCE-{suffix}",
        memo="Integration test returned check",
    )
    record_supplier_check_transfer_bounce(transfer_id=bounced_transfer)

    with session_scope() as db:
        clear_transfer = db.get(TreasuryCheckTransfer, cleared_transfer)
        bounce_transfer = db.get(TreasuryCheckTransfer, bounced_transfer)
        clear_check = db.get(TreasuryCheck, cleared_check)
        bounce_check = db.get(TreasuryCheck, bounced_check)
        clear_payment = db.get(SupplierPayment, clear_transfer.supplier_payment_id)
        bounce_payment = db.get(SupplierPayment, bounce_transfer.supplier_payment_id)
        settlement = db.get(JournalEntry, clear_transfer.settlement_journal_entry_id)
        original_bounce_settlement = db.get(JournalEntry, bounce_transfer.settlement_journal_entry_id)
        reversal = db.get(JournalEntry, bounce_transfer.reversal_journal_entry_id)
        reversal_lines = list(db.scalars(select(JournalLine).where(
            JournalLine.journal_entry_id == reversal.id
        )))
        if clear_transfer.status != "cleared" or clear_check.status != "cleared":
            raise AssertionError("Supplier-acknowledged check did not reach cleared state.")
        if clear_payment.status != "posted" or settlement.status != "posted":
            raise AssertionError("Cleared supplier payment or its settlement journal is missing.")
        if bounce_transfer.status != "bounced" or bounce_check.status != "bounced":
            raise AssertionError("Bounced supplier check did not reach bounced state.")
        if bounce_payment.status != "reversed" or original_bounce_settlement.status != "posted":
            raise AssertionError("Bounce did not preserve original journal and reverse payment status.")
        if reversal.status != "posted" or sum(x.debit_minor for x in reversal_lines) != 10000:
            raise AssertionError("Balanced reversal debit was not posted.")
        if sum(x.credit_minor for x in reversal_lines) != 10000:
            raise AssertionError("Balanced reversal credit was not posted.")
        if db.query(TreasuryCheckAllocationReversal).filter(
            TreasuryCheckAllocationReversal.allocation_id.in_(
                select(TreasuryCheckAllocationReversal.allocation_id)
            )
        ).count() < 1:
            raise AssertionError("Bounce did not append allocation reversals.")
    print("PostgreSQL received-check delivery, acknowledgment, clearance and bounce reversal: passed")


if __name__ == "__main__":
    main()
