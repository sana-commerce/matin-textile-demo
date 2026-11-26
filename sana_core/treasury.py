"""Treasury and general-ledger application services.

Received cheques enter custody first. Allocation to a payable, factory or other
beneficiary is a separate later transaction and is never inferred at receipt.
"""
from __future__ import annotations
from datetime import datetime, timezone
from sqlalchemy import select, func
from .db import session_scope
from .models import TreasuryCheck, TreasuryCheckAllocation, JournalEntry, JournalLine, LedgerAccount, AuditEvent

def receive_check(*, organization_id: str, check_number: str, amount_minor: int,
                  due_date: datetime, received_from_person_id: str | None = None,
                  branch_id: str | None = None, bank_name: str | None = None,
                  currency: str = "IRR", created_by: str | None = None, memo: str | None = None) -> str:
    if amount_minor <= 0:
        raise ValueError("Check amount must be positive.")
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        row = TreasuryCheck(organization_id=organization_id, branch_id=branch_id,
            direction="received", check_number=check_number.strip(), bank_name=bank_name,
            amount_minor=amount_minor, currency=currency, received_from_person_id=received_from_person_id,
            received_at=now, due_date=due_date, status="in_custody", created_by=created_by, memo=memo)
        db.add(row)
        db.flush()
        db.add(AuditEvent(organization_id=organization_id, actor_user_id=created_by,
            event_code="treasury.check.received", entity_type="treasury_check", entity_id=row.id,
            details={"amount_minor": amount_minor, "currency": currency, "check_number": check_number}))
        return row.id

def allocate_check(*, check_id: str, target_type: str, target_id: str, amount_minor: int,
                   allocated_by: str | None = None, memo: str | None = None) -> str:
    if amount_minor <= 0:
        raise ValueError("Allocation amount must be positive.")
    with session_scope() as db:
        check = db.scalar(select(TreasuryCheck).where(TreasuryCheck.id == check_id).with_for_update())
        if check is None:
            raise LookupError("Treasury check not found.")
        if check.direction != "received" or check.status not in {"in_custody", "deposited"}:
            raise ValueError("Only received checks in custody or deposited can be allocated.")
        allocated = db.scalar(select(func.coalesce(func.sum(TreasuryCheckAllocation.amount_minor), 0)).where(
            TreasuryCheckAllocation.check_id == check_id)) or 0
        if allocated + amount_minor > check.amount_minor:
            raise ValueError("Allocation exceeds the unallocated check balance.")
        row = TreasuryCheckAllocation(check_id=check_id, target_type=target_type,
            target_id=target_id, amount_minor=amount_minor, allocated_by=allocated_by, memo=memo)
        db.add(row)
        db.flush()
        db.add(AuditEvent(organization_id=check.organization_id, actor_user_id=allocated_by,
            event_code="treasury.check.allocated", entity_type="treasury_check", entity_id=check_id,
            details={"target_type": target_type, "target_id": target_id, "amount_minor": amount_minor}))
        return row.id

def post_journal_entry(*, organization_id: str, entry_no: str, description: str,
                       lines: list[dict], branch_id: str | None = None,
                       created_by: str | None = None, source_type: str | None = None,
                       source_id: str | None = None) -> str:
    if len(lines) < 2:
        raise ValueError("A journal entry requires at least two lines.")
    debit = sum(int(line.get("debit_minor", 0)) for line in lines)
    credit = sum(int(line.get("credit_minor", 0)) for line in lines)
    if debit <= 0 or debit != credit:
        raise ValueError("Journal entry must balance: total debit must equal total credit and be positive.")
    for line in lines:
        d, c = int(line.get("debit_minor", 0)), int(line.get("credit_minor", 0))
        if d < 0 or c < 0 or (d and c):
            raise ValueError("Each journal line must have non-negative debit or credit, not both.")
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        account_ids = {line["account_id"] for line in lines}
        accounts = db.scalars(select(LedgerAccount).where(
            LedgerAccount.id.in_(account_ids), LedgerAccount.organization_id == organization_id,
            LedgerAccount.is_active.is_(True))).all()
        if len(accounts) != len(account_ids):
            raise ValueError("One or more ledger accounts are missing, inactive or outside this organization.")
        entry = JournalEntry(organization_id=organization_id, branch_id=branch_id,
            entry_no=entry_no, entry_date=now, description=description, status="posted",
            source_type=source_type, source_id=source_id, posted_at=now, created_by=created_by)
        db.add(entry)
        db.flush()
        for line in lines:
            db.add(JournalLine(journal_entry_id=entry.id, account_id=line["account_id"],
                description=line.get("description"), debit_minor=int(line.get("debit_minor", 0)),
                credit_minor=int(line.get("credit_minor", 0)), currency=line.get("currency", "IRR")))
        db.add(AuditEvent(organization_id=organization_id, actor_user_id=created_by,
            event_code="accounting.journal.posted", entity_type="journal_entry", entity_id=entry.id,
            details={"entry_no": entry_no, "debit_minor": debit, "credit_minor": credit}))
        return entry.id
