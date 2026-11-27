"""PostgreSQL integration for many-to-many bank reconciliation allocations."""
import uuid
import hashlib
import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select, update
from sana_core.db import session_scope
from sana_core.models import (
    BankMatch, BankStatement, BankStatementLine, JournalEntry, JournalLine,
    BankReconciliationAdjustment, BankReconciliationSnapshot,
    LedgerAccount, Organization, TreasuryCheck,
    TreasuryCheckEvent, User, Membership, Role, Permission, RolePermission,
)
from sana_core.bank_reconciliation import (
    BankReconciliationError, add_bank_statement_line, calculate_bank_reconciliation_report,
    confirm_bank_match_allocation, confirm_bank_ledger_line_allocation,
    create_bank_statement, finalize_bank_statement, ignore_bank_statement_line, reject_bank_reconciliation_adjustment,
    request_bank_reconciliation_adjustment, approve_bank_reconciliation_adjustment,
    reverse_bank_reconciliation_adjustment, reverse_bank_match_allocation,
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
        adjustment_bank = LedgerAccount(
            organization_id=org.id, code=f"ADJBANK-{suffix}", title="Adjustment test bank",
            account_type="asset", currency="IRR", is_active=True,
        )
        expense = LedgerAccount(
            organization_id=org.id, code=f"EXP-{suffix}", title="Bank fees",
            account_type="expense", currency="IRR", is_active=True,
        )
        requester = User(username=f"bank-request-{suffix}", password_hash="test-hash")
        approver = User(username=f"bank-approve-{suffix}", password_hash="test-hash")
        reverser = User(username=f"bank-reverse-{suffix}", password_hash="test-hash")
        unprivileged = User(username=f"bank-unprivileged-{suffix}", password_hash="test-hash")
        role = Role(code=f"BANK-ROLE-{suffix}", title="Bank adjustment test")
        unprivileged_role = Role(code=f"BANK-NO-PERM-{suffix}", title="No bank adjustment permission")
        db.add_all([bank, clearing, adjustment_bank, expense, requester, approver, reverser, unprivileged, role, unprivileged_role])
        db.flush()
        required_permissions = {
            "bank_adjustment.view", "bank_adjustment.request",
            "bank_adjustment.approve", "bank_adjustment.reject",
            "bank_adjustment.reverse",
        }
        permission_rows = list(db.scalars(select(Permission).where(
            Permission.code.in_(required_permissions)
        )))
        if {row.code for row in permission_rows} != required_permissions:
            raise AssertionError("Bank adjustment permission migration did not register every required permission.")
        db.add_all([
            RolePermission(role_id=role.id, permission_id=permission.id)
            for permission in permission_rows
        ])
        db.add_all([
            Membership(user_id=requester.id, organization_id=org.id, role_id=role.id, is_active=True),
            Membership(user_id=approver.id, organization_id=org.id, role_id=role.id, is_active=True),
            Membership(user_id=reverser.id, organization_id=org.id, role_id=role.id, is_active=True),
            Membership(user_id=unprivileged.id, organization_id=org.id, role_id=unprivileged_role.id, is_active=True),
        ])
        bank_id, clearing_id, adjustment_bank_id, expense_id, org_id = bank.id, clearing.id, adjustment_bank.id, expense.id, org.id
        requester_id, approver_id, reverser_id, unprivileged_id = requester.id, approver.id, reverser.id, unprivileged.id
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
        period_start=now - timedelta(days=1),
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
        snapshot = db.scalar(select(BankReconciliationSnapshot).where(
            BankReconciliationSnapshot.statement_id == statement_id,
            BankReconciliationSnapshot.snapshot_version == 1,
        ))
        if snapshot is None or snapshot.reconciliation_status != "balanced":
            raise AssertionError("Finalized bank statement did not persist a balanced snapshot.")
        expected_hash = hashlib.sha256(json.dumps(
            snapshot.report_json, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")).hexdigest()
        if snapshot.report_sha256 != expected_hash:
            raise AssertionError("Bank reconciliation snapshot SHA-256 does not match its JSON payload.")
        snapshot_id = snapshot.id

    for operation in ("update", "delete"):
        try:
            with session_scope() as db:
                if operation == "update":
                    db.execute(update(BankReconciliationSnapshot).where(
                        BankReconciliationSnapshot.id == snapshot_id
                    ).values(reconciliation_status="open"))
                else:
                    db.execute(delete(BankReconciliationSnapshot).where(
                        BankReconciliationSnapshot.id == snapshot_id
                    ))
        except Exception as exc:
            if "Bank reconciliation snapshots are immutable" not in str(exc):
                raise
        else:
            raise AssertionError(f"Bank reconciliation snapshot {operation} was not blocked by PostgreSQL.")

    report = calculate_bank_reconciliation_report(
        statement_id=statement_id, period_start=now - timedelta(days=1),
    )
    if report["status"] != "balanced" or report["adjusted_difference_minor"] != 0:
        raise AssertionError("Fully matched bank statement did not reconcile to the general ledger.")

    # A non-treasury bank movement must also be matchable directly to a GL line.
    later = now + timedelta(days=1)
    with session_scope() as db:
        entry = JournalEntry(
            organization_id=org_id, entry_no=f"JE-DIRECT-{suffix}",
            entry_date=later, description="Direct bank ledger match",
            status="posted", source_type="test", source_id=suffix, posted_at=later,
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
        statement_reference=f"DIRECT-{suffix}", statement_date=later,
        period_start=later,
        currency="IRR", opening_balance_minor=1000, closing_balance_minor=1250,
    )
    direct_line = add_bank_statement_line(
        statement_id=direct_statement, line_number=1, transaction_date=later,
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
    direct_report = calculate_bank_reconciliation_report(
        statement_id=direct_statement, period_start=later,
    )
    if direct_report["status"] != "balanced" or direct_report["ledger"]["opening_balance_minor"] != 1000:
        raise AssertionError("Direct GL line matching did not reconcile opening and closing balances.")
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
        statement_reference=f"MIXED-{suffix}", statement_date=later,
        period_start=later,
        currency="IRR", opening_balance_minor=1000, closing_balance_minor=1250,
    )
    mixed_line = add_bank_statement_line(
        statement_id=mixed_statement, line_number=1, transaction_date=later,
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

    # A documented ignored bank item can be an explicit exception, not a silent match.
    later2 = now + timedelta(days=2)
    with session_scope() as db:
        entry = JournalEntry(
            organization_id=org_id, entry_no=f"JE-OPEN-{suffix}",
            entry_date=later2, description="Matched GL movement",
            status="posted", source_type="test", source_id=suffix, posted_at=later2,
        )
        db.add(entry)
        db.flush()
        open_gl_line = JournalLine(
            journal_entry_id=entry.id, account_id=bank_id,
            description="Matched ledger deposit", debit_minor=30,
            credit_minor=0, currency="IRR",
        )
        db.add_all([
            open_gl_line,
            JournalLine(
                journal_entry_id=entry.id, account_id=clearing_id,
                description="Matched ledger counter-entry", debit_minor=0,
                credit_minor=30, currency="IRR",
            ),
        ])
        db.flush()
        open_gl_line_id = open_gl_line.id
    open_statement = create_bank_statement(
        organization_id=org_id, ledger_account_id=bank_id,
        statement_reference=f"OPEN-{suffix}", statement_date=later2,
        period_start=later2,
        currency="IRR", opening_balance_minor=1250, closing_balance_minor=1330,
    )
    ignored_line = add_bank_statement_line(
        statement_id=open_statement, line_number=1, transaction_date=later2,
        description="Documented bank-only exception", amount_minor=50, currency="IRR",
    )
    matched_open_line = add_bank_statement_line(
        statement_id=open_statement, line_number=2, transaction_date=later2,
        description="Matched bank deposit", amount_minor=30, currency="IRR",
    )
    ignore_bank_statement_line(
        line_id=ignored_line, reason="Bank narrative is informational only",
    )
    confirm_bank_ledger_line_allocation(
        line_id=matched_open_line, journal_line_id=open_gl_line_id, amount_minor=30,
    )
    finalize_bank_statement(open_statement)
    open_report = calculate_bank_reconciliation_report(
        statement_id=open_statement, period_start=later2,
    )
    if open_report["status"] != "balanced_with_exceptions":
        raise AssertionError("Documented ignored bank items were not reported as explicit exceptions.")
    if open_report["ignored_bank_movement_minor"] != 50 or open_report["unmatched_ledger_movement_minor"] != 0:
        raise AssertionError("Ignored bank exceptions or matched ledger movement were reported incorrectly.")
    if open_report["exception_adjusted_difference_minor"] != 0:
        raise AssertionError("Documented exception did not explain the reconciliation difference.")
    with session_scope() as db:
        exception_snapshot = db.scalar(select(BankReconciliationSnapshot).where(
            BankReconciliationSnapshot.statement_id == open_statement,
        ))
        if exception_snapshot is None or exception_snapshot.reconciliation_status != "balanced_with_exceptions":
            raise AssertionError("Finalized exception statement did not retain its exception snapshot.")

    with session_scope() as db:
        match = db.get(BankMatch, direct_match)
        if match is None or match.treasury_event_id is not None or match.journal_line_id != bank_gl_line_id:
            raise AssertionError("Direct bank-to-ledger match was not persisted correctly.")
        db.delete(match)  # Keep the 0058 downgrade safely reversible in this disposable test DB.


    # Dual-control bank fee adjustment: request, reject self-approval, post, reconcile and reverse.
    adjustment_statement = create_bank_statement(
        organization_id=org_id, ledger_account_id=adjustment_bank_id,
        statement_reference=f"ADJ-{suffix}", statement_date=later2,
        period_start=later2,
        currency="IRR", opening_balance_minor=0, closing_balance_minor=-20,
    )
    fee_line = add_bank_statement_line(
        statement_id=adjustment_statement, line_number=1, transaction_date=later2,
        description="Bank service fee", amount_minor=-20, currency="IRR",
    )
    try:
        request_bank_reconciliation_adjustment(
            statement_id=adjustment_statement, statement_line_id=fee_line,
            offset_account_id=expense_id, amount_minor=20, bank_effect="decrease",
            reason_code="bank_fee", description="Unauthorized bank fee request",
            requested_by=unprivileged_id,
        )
    except BankReconciliationError:
        pass
    else:
        raise AssertionError("Active membership without bank-adjustment permission was accepted.")
    adjustment_id = request_bank_reconciliation_adjustment(
        statement_id=adjustment_statement, statement_line_id=fee_line,
        offset_account_id=expense_id, amount_minor=20, bank_effect="decrease",
        reason_code="bank_fee", description="Monthly bank service fee",
        requested_by=requester_id,
    )
    try:
        approve_bank_reconciliation_adjustment(
            adjustment_id=adjustment_id, approved_by=requester_id,
        )
    except BankReconciliationError:
        pass
    else:
        raise AssertionError("Adjustment self-approval was not rejected.")
    journal_id = approve_bank_reconciliation_adjustment(
        adjustment_id=adjustment_id, approved_by=approver_id,
    )
    adjustment_report = calculate_bank_reconciliation_report(
        statement_id=adjustment_statement, period_start=later2,
    )
    if adjustment_report["status"] != "balanced" or adjustment_report["adjusted_difference_minor"] != 0:
        raise AssertionError("Approved bank fee adjustment did not reconcile bank and ledger.")
    with session_scope() as db:
        adjustment = db.get(BankReconciliationAdjustment, adjustment_id)
        if adjustment.status != "posted" or adjustment.journal_entry_id != journal_id:
            raise AssertionError("Approved adjustment journal was not linked to its adjustment.")
        posted_lines = list(db.scalars(select(JournalLine).where(
            JournalLine.journal_entry_id == journal_id
        )))
        if sum(int(row.debit_minor) for row in posted_lines) != 20 or sum(int(row.credit_minor) for row in posted_lines) != 20:
            raise AssertionError("Bank adjustment journal is not balanced.")
    try:
        reverse_bank_reconciliation_adjustment(
            adjustment_id=adjustment_id, reversed_by=approver_id,
            reason="Self-reversal must be blocked",
        )
    except BankReconciliationError:
        pass
    else:
        raise AssertionError("Original adjustment approver was allowed to reverse their own posting.")
    reversal_id = reverse_bank_reconciliation_adjustment(
        adjustment_id=adjustment_id, reversed_by=reverser_id,
        reason="Integration test reversal",
    )
    with session_scope() as db:
        adjustment = db.get(BankReconciliationAdjustment, adjustment_id)
        if adjustment.status != "reversed" or adjustment.reversal_journal_entry_id != reversal_id:
            raise AssertionError("Bank adjustment reversal was not recorded.")
        reversal_lines = list(db.scalars(select(JournalLine).where(
            JournalLine.journal_entry_id == reversal_id
        )))
        if sum(int(row.debit_minor) for row in reversal_lines) != 20 or sum(int(row.credit_minor) for row in reversal_lines) != 20:
            raise AssertionError("Bank adjustment reversal journal is not balanced.")
    after_reversal = calculate_bank_reconciliation_report(
        statement_id=adjustment_statement, period_start=later2,
    )
    if after_reversal["status"] != "open":
        raise AssertionError("Reversed bank adjustment incorrectly remained reconciled.")

    # Remove generic GL-only matches from this disposable database so migration 0058
    # can safely demonstrate its guarded downgrade without discarding user data.
    with session_scope() as db:
        generic_matches = list(db.scalars(select(BankMatch).where(
            BankMatch.treasury_event_id.is_(None)
        )))
        for row in generic_matches:
            db.delete(row)

    # The migration downgrade intentionally refuses to erase generic ledger-line references.
    # This disposable integration fixture removes those rows only after all assertions completed.
    with session_scope() as db:
        generic_matches = list(db.scalars(select(BankMatch).where(
            BankMatch.treasury_event_id.is_(None)
        )))
        for row in generic_matches:
            db.delete(row)

    print("PostgreSQL many-to-many bank reconciliation allocation: passed")


if __name__ == "__main__":
    main()
