"""Treasury and general-ledger application services.

Received cheques enter custody first. Allocation to a payable, factory or other
beneficiary is a separate later transaction and is never inferred at receipt.
"""
from __future__ import annotations
from datetime import datetime, timezone
from sqlalchemy import select, func
from .db import session_scope
from .models import TreasuryCheck, TreasuryCheckAllocation, TreasuryCheckEvent, JournalEntry, JournalLine, LedgerAccount, AuditEvent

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
            received_at=now, due_date=due_date, status="in_custody",
            allocation_status="unallocated", current_custodian="business_custody",
            created_by=created_by, memo=memo)
        db.add(row)
        db.flush()
        db.add(TreasuryCheckEvent(
            check_id=row.id, event_code="received", to_status="in_custody",
            to_allocation_status="unallocated", to_custodian="business_custody",
            occurred_at=now, actor_user_id=created_by, memo=memo,
        ))
        db.add(AuditEvent(organization_id=organization_id, actor_user_id=created_by,
            event_code="treasury.check.received", entity_type="treasury_check", entity_id=row.id,
            details={"amount_minor": amount_minor, "currency": currency, "check_number": check_number}))
        return row.id

def allocate_check(*, check_id: str, target_type: str, target_id: str, amount_minor: int,
                   allocated_by: str | None = None, memo: str | None = None) -> str:
    """Compatibility entry point; finance owns allocation rules and status transitions."""
    from .finance import allocate_received_check
    return allocate_received_check(
        check_id=check_id,
        target_type=target_type,
        target_id=target_id,
        amount_minor=amount_minor,
        allocated_by=allocated_by,
        memo=memo,
    )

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


_CHECK_TRANSITIONS = {
    "deposit": ({"in_custody"}, "deposited"),
    "clear": ({"deposited"}, "cleared"),
    "bounce": ({"deposited"}, "bounced"),
    "return": ({"in_custody", "deposited", "bounced"}, "returned"),
    "redeposit": ({"bounced"}, "deposited"),
}


def resolve_check_transition(current_status: str, action: str) -> str:
    """Pure transition guard shared by tests and the transactional service."""
    if action not in _CHECK_TRANSITIONS:
        raise ValueError("Unsupported check lifecycle action.")
    allowed_from, next_status = _CHECK_TRANSITIONS[action]
    if current_status not in allowed_from:
        raise ValueError(f"Action '{action}' is not valid from status '{current_status}'.")
    return next_status


def transition_received_check(*, check_id: str, action: str,
                              actor_user_id: str | None = None,
                              memo: str | None = None) -> str:
    """Record a controlled lifecycle transition for a received check."""
    with session_scope() as db:
        check = db.scalar(
            select(TreasuryCheck).where(TreasuryCheck.id == check_id).with_for_update()
        )
        if check is None:
            raise ValueError("Treasury check was not found.")
        if check.direction != "received":
            raise ValueError("This lifecycle action is only supported for received checks.")
        previous_status = check.status
        next_status = resolve_check_transition(previous_status, action)
        check.status = next_status
        db.add(TreasuryCheckEvent(
            check_id=check.id, event_code=action,
            from_status=previous_status, to_status=next_status,
            from_allocation_status=check.allocation_status,
            to_allocation_status=check.allocation_status,
            from_custodian=check.current_custodian, to_custodian=check.current_custodian,
            amount_minor=int(check.amount_minor) if action in {"clear", "bounce", "return"} else None,
            occurred_at=datetime.now(timezone.utc), actor_user_id=actor_user_id, memo=memo,
        ))
        db.add(AuditEvent(
            organization_id=check.organization_id, actor_user_id=actor_user_id,
            event_code=f"treasury.check.{action}", entity_type="treasury_check",
            entity_id=check.id, details={"from_status": previous_status, "to_status": next_status},
        ))
        return check.id


def transfer_check_custody(*, check_id: str, new_custodian: str,
                           actor_user_id: str | None = None,
                           memo: str | None = None) -> str:
    """Transfer physical custody while preserving the check's lifecycle state."""
    holder = new_custodian.strip()
    if not holder:
        raise ValueError("New custodian is required.")
    with session_scope() as db:
        check = db.scalar(
            select(TreasuryCheck).where(TreasuryCheck.id == check_id).with_for_update()
        )
        if check is None:
            raise ValueError("Treasury check was not found.")
        if check.direction != "received" or check.status in {"cleared", "returned"}:
            raise ValueError("Custody cannot be transferred for this check.")
        previous_holder = check.current_custodian
        check.current_custodian = holder
        db.add(TreasuryCheckEvent(
            check_id=check.id, event_code="custody_transferred",
            from_status=check.status, to_status=check.status,
            from_allocation_status=check.allocation_status,
            to_allocation_status=check.allocation_status,
            from_custodian=previous_holder, to_custodian=holder,
            occurred_at=datetime.now(timezone.utc), actor_user_id=actor_user_id, memo=memo,
        ))
        db.add(AuditEvent(
            organization_id=check.organization_id, actor_user_id=actor_user_id,
            event_code="treasury.check.custody_transferred", entity_type="treasury_check",
            entity_id=check.id, details={"from": previous_holder, "to": holder},
        ))
        return check.id



_ISSUED_CHECK_TRANSITIONS = {
    "issue": ({"prepared"}, "issued", "beneficiary"),
    "present": ({"issued"}, "presented", "bank"),
    "clear": ({"presented"}, "cleared", "bank"),
    "bounce": ({"presented"}, "bounced", "bank"),
    "void": ({"prepared"}, "voided", "business_custody"),
    "stop_payment": ({"issued"}, "stopped", "beneficiary"),
}


def resolve_issued_check_transition(current_status: str, action: str) -> tuple[str, str]:
    """Resolve an issued-check action to its next status and custody holder."""
    if action not in _ISSUED_CHECK_TRANSITIONS:
        raise ValueError("Unsupported issued-check lifecycle action.")
    allowed_from, next_status, next_custodian = _ISSUED_CHECK_TRANSITIONS[action]
    if current_status not in allowed_from:
        raise ValueError(
            f"Action '{action}' is not valid from issued-check status '{current_status}'."
        )
    return next_status, next_custodian


def create_issued_check(
    *,
    organization_id: str,
    check_number: str,
    amount_minor: int,
    due_date: datetime,
    issued_to_person_id: str | None = None,
    branch_id: str | None = None,
    bank_name: str | None = None,
    currency: str = "IRR",
    created_by: str | None = None,
    memo: str | None = None,
) -> str:
    """Create an outgoing check in prepared state before it is handed to a beneficiary."""
    number = check_number.strip()
    if not number:
        raise ValueError("Check number is required.")
    if int(amount_minor) <= 0:
        raise ValueError("Check amount must be positive.")
    with session_scope() as db:
        row = TreasuryCheck(
            organization_id=organization_id,
            branch_id=branch_id,
            direction="issued",
            check_number=number,
            bank_name=bank_name,
            amount_minor=int(amount_minor),
            currency=currency,
            issued_to_person_id=issued_to_person_id,
            issued_at=datetime.now(timezone.utc),
            due_date=due_date,
            status="prepared",
            allocation_status="unallocated",
            current_custodian="business_custody",
            created_by=created_by,
            memo=memo,
        )
        db.add(row)
        db.flush()
        db.add(TreasuryCheckEvent(
            check_id=row.id,
            event_code="issued_check_prepared",
            to_status="prepared",
            to_allocation_status="unallocated",
            to_custodian="business_custody",
            occurred_at=datetime.now(timezone.utc),
            actor_user_id=created_by,
            memo=memo,
        ))
        db.add(AuditEvent(
            organization_id=organization_id,
            actor_user_id=created_by,
            event_code="treasury.check.issued_prepared",
            entity_type="treasury_check",
            entity_id=row.id,
            details={"amount_minor": int(amount_minor), "currency": currency, "check_number": number},
        ))
        return row.id


def transition_issued_check(
    *,
    check_id: str,
    action: str,
    actor_user_id: str | None = None,
    memo: str | None = None,
) -> str:
    """Advance an outgoing check through issue, presentation, clearing or stop/void."""
    with session_scope() as db:
        check = db.scalar(
            select(TreasuryCheck).where(TreasuryCheck.id == check_id).with_for_update()
        )
        if check is None:
            raise ValueError("Treasury check was not found.")
        if check.direction != "issued":
            raise ValueError("This lifecycle action is only supported for issued checks.")
        previous_status = check.status
        previous_custodian = check.current_custodian
        next_status, next_custodian = resolve_issued_check_transition(previous_status, action)
        check.status = next_status
        check.current_custodian = next_custodian
        db.add(TreasuryCheckEvent(
            check_id=check.id,
            event_code=f"issued_{action}",
            from_status=previous_status,
            to_status=next_status,
            from_allocation_status=check.allocation_status,
            to_allocation_status=check.allocation_status,
            from_custodian=previous_custodian,
            to_custodian=next_custodian,
            amount_minor=int(check.amount_minor) if action in {"clear", "bounce"} else None,
            occurred_at=datetime.now(timezone.utc),
            actor_user_id=actor_user_id,
            memo=memo,
        ))
        db.add(AuditEvent(
            organization_id=check.organization_id,
            actor_user_id=actor_user_id,
            event_code=f"treasury.check.issued_{action}",
            entity_type="treasury_check",
            entity_id=check.id,
            details={
                "from_status": previous_status,
                "to_status": next_status,
                "from_custodian": previous_custodian,
                "to_custodian": next_custodian,
            },
        ))
        return check.id
