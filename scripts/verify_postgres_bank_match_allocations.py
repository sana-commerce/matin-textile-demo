"""PostgreSQL integration for many-to-many bank reconciliation allocations."""
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sana_core.db import session_scope
from sana_core.models import (
    BankMatch, BankStatement, BankStatementLine, JournalEntry, JournalLine,
    LedgerAccount, Organization, TreasuryCheck, TreasuryCheckEvent,
)
from sana_core.bank_reconciliation import (
    BankReconciliationError, add_bank_statement_line, confirm_bank_match_allocation,
    confirm_bank_ledger_line_allocation, create_bank_statement,
    finalize_bank_statement, reverse_bank_match_allocation,
)


def main():
    suffix = uuid.uuid4().hex[:10]
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        org = Organization(
            code=f"BANK-{suffix}", legal_name="SANA bank reconciliation test",
            display_name="SANA bank reconciliation test",
        )
        db.add(org)
        db.flush()
        bank = LedgerAccount(
            organization_id=org.id, code=f"BANK-{suffix}", title="Test bank",
            account_type="asset", currency="IRR", is_active=True,
        )
        clearing = LedgerAccount(
            organization_id=org.id, code=f"CLR-{suffix}", title="Clearing",
            account_type="liability", currency="IRR", is_active=True,
        )
        db.add_all([bank, clearing])
        db.flush()
        bank_id, clearing_id, org_id = bank.id, clearing.id, org.id
        event_ids = []
        for index, amount in enumerate((600, 400), start=1):
            check = TreasuryCheck(
                organization_id=org.id, direction="received",
                check_number=f"RC-{suffix}-{index}", amount_minor=amount,
                currency="IRR", received_at=now, due_date=now + timedelta(days=5),
                status="cleared", allocation_status="unallocated",
                current_custodian="bank",
            )
            db.add(check)
            db.flush()
            entry = JournalEntry(
                organization_id=org.id, entry_no=f"JE-BANK-{suffix}-{index}",
                entry_date=now, description="Bank receipt test",
                status="posted", source_type="test", source_id=check.id,
                posted_at=now,
            )
            db.add(entry)
            db.flush()
            db.add_all([
                JournalLine(
                    journal_entry_id=entry.id, account_id=bank.id,
                    description="Bank deposit", debit_minor=amount,
                    credit_minor=0, currency="IRR",
                ),
                JournalLine(
                    journal_entry_id=entry.id, account_id=clearing.id,
                    description="Counter-entry", debit_minor=0,
                    credit_minor=amount, currency="IRR",
                ),
            ])
            event = TreasuryCheckEvent(
                check_id=check.id, event_code="clear", amount_minor=amount,
                occurred_at=now, accounting_journal_entry_id=entry.id,
            )
            db.add(event)
            db.flush()
            event_ids.append(event.id)

    statement_id = create_bank_statement(
        organization_id=org_id, ledger_account_id=bank_id,
        statement_reference=f"ST-{suffix}", statement_date=now,
        currency="IRR", opening_balance_minor=0, closing_balance_minor=1000,
    )
    line_a = add_bank_statement_line(
        statement_id=statement_id, line_number=1, transaction_date=now,
        description="Combined bank deposit", amount_minor=700, currency="IRR",
    )
    line_b = add_bank_statement_line(
        statement_id=statement_id, line_number=2, transaction_date=now,
        description="Split bank deposit", amount_minor=300, currency="IRR",
    )

    first = confirm_bank_match_allocation(
        line_id=line_a, treasury_event_id=event_ids[0], amount_minor=300,
    )
    second = confirm_bank_match_allocation(
        line_id=line_b, treasury_event_id=event_ids[0], amount_minor=300,
    )
    third = confirm_bank_match_allocation(
        line_id=line_a, treasury_event_id=event_ids[1], amount_minor=400,
    )
    try:
        confirm_bank_match_allocation(
            line_id=line_b, treasury_event_id=event_ids[1], amount_minor=1,
        )
    except BankReconciliationError:
        pass
    else:
        raise AssertionError("Treasury event over-allocation was not rejected.")

    reverse_bank_match_allocation(match_id=second, reason="Integration test reversal")
    try:
        finalize_bank_statement(statement_id)
    except BankReconciliationError:
        pass
    else:
        raise AssertionError("A partially matched statement was incorrectly finalized.")

    confirm_bank_match_allocation(
        line_id=line_b, treasury_event_id=event_ids[0], amount_minor=300,
    )
    finalize_bank_statement(statement_id)

    with session_scope() as db:
        statement = db.get(BankStatement, statement_id)
        rows = list(db.scalars(select(BankMatch).where(
            BankMatch.bank_statement_line_id.in_([line_a, line_b])
        )))
        if statement.status != "reconciled":
            raise AssertionError("Fully allocated bank statement did not finalize.")
        if len([row for row in rows if row.status == "active"]) != 3:
            raise AssertionError("Expected exactly three active bank match allocations.")
        if not any(row.status == "reversed" for row in rows):
            raise AssertionError("Reversal history was not preserved.")

    # A non-treasury bank movement must also be matchable directly to a GL line.
    with session_scope() as db:
        entry = JournalEntry(
            organization_id=org_id, entry_no=f"JE-DIRECT-{suffix}",
            entry_date=now, description="Direct bank ledger match",
            status="posted", source_type="test", source_id=suffix, posted_at=now,
        )
        db.add(entry)
        db.flush()
        bank_gl_line = JournalLine(
            journal_entry_id=entry.id, account_id=bank_id,
            description="Direct bank deposit", debit_minor=250,
            credit_minor=0, currency="IRR",
        )
        db.add_all([
            bank_gl_line,
            JournalLine(
                journal_entry_id=entry.id, account_id=clearing_id,
                description="Direct counter-entry", debit_minor=0,
                credit_minor=250, currency="IRR",
            ),
        ])
        db.flush()
        bank_gl_line_id = bank_gl_line.id

    direct_statement = create_bank_statement(
        organization_id=org_id, ledger_account_id=bank_id,
        statement_reference=f"DIRECT-{suffix}", statement_date=now,
        currency="IRR", opening_balance_minor=0, closing_balance_minor=250,
    )
    direct_line = add_bank_statement_line(
        statement_id=direct_statement, line_number=1, transaction_date=now,
        description="Unclassified bank credit", amount_minor=250, currency="IRR",
    )
    direct_match = confirm_bank_ledger_line_allocation(
        line_id=direct_line, journal_line_id=bank_gl_line_id, amount_minor=250,
    )
    try:
        confirm_bank_ledger_line_allocation(
            line_id=direct_line, journal_line_id=bank_gl_line_id, amount_minor=1,
        )
    except BankReconciliationError:
        pass
    else:
        raise AssertionError("Direct GL line over-allocation was not rejected.")
    finalize_bank_statement(direct_statement)
    # The same ledger line cannot be matched again through the treasury-event path.
    with session_scope() as db:
        entry = db.get(JournalEntry, db.scalar(select(JournalLine.journal_entry_id).where(
            JournalLine.id == bank_gl_line_id
        )))
        check = TreasuryCheck(
            organization_id=org_id, direction="received",
            check_number=f"MIXED-{suffix}", amount_minor=250, currency="IRR",
            received_at=now, due_date=now + timedelta(days=5),
            status="cleared", allocation_status="unallocated", current_custodian="bank",
        )
        db.add(check)
        db.flush()
        event = TreasuryCheckEvent(
            check_id=check.id, event_code="clear", amount_minor=250,
            occurred_at=now, accounting_journal_entry_id=entry.id,
        )
        db.add(event)
        db.flush()
        mixed_event_id = event.id
    mixed_statement = create_bank_statement(
        organization_id=org_id, ledger_account_id=bank_id,
        statement_reference=f"MIXED-{suffix}", statement_date=now,
        currency="IRR", opening_balance_minor=0, closing_balance_minor=250,
    )
    mixed_line = add_bank_statement_line(
        statement_id=mixed_statement, line_number=1, transaction_date=now,
        description="Already matched GL movement", amount_minor=250, currency="IRR",
    )
    try:
        confirm_bank_match_allocation(
            line_id=mixed_line, treasury_event_id=mixed_event_id, amount_minor=250,
        )
    except BankReconciliationError:
        pass
    else:
        raise AssertionError("A generic GL match was reused through the treasury-event path.")

    with session_scope() as db:
        match = db.get(BankMatch, direct_match)
        if match is None or match.treasury_event_id is not None or match.journal_line_id != bank_gl_line_id:
            raise AssertionError("Direct bank-to-ledger match was not persisted correctly.")
        db.delete(match)  # Keep the 0058 downgrade safely reversible in this disposable test DB.

    print("PostgreSQL many-to-many bank reconciliation allocation: passed")


if __name__ == "__main__":
    main()
