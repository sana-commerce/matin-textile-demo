"""Transactional accounting and treasury services for the SANA foundation.

All money values are stored as integer minor units. Received checks enter custody
first; allocations are separate, reversible only through explicit future workflows.
"""
from __future__ import annotations

from datetime import datetime, timezone
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .db import session_scope
from .models import (
    JournalEntry, JournalLine, LedgerAccount,
    TreasuryCheck, TreasuryCheckAllocation, TreasuryCheckEvent,
)


class FinanceRuleError(ValueError):
    """A business rule prevents a financial operation."""


def _allocation_status(check_amount_minor: int, allocated_total_minor: int) -> str:
    """Return the persisted state after an allocation; reject impossible totals."""
    if check_amount_minor <= 0 or allocated_total_minor < 0:
        raise FinanceRuleError("Check and allocation amounts must be valid positive totals.")
    if allocated_total_minor > check_amount_minor:
        raise FinanceRuleError("Allocation exceeds the check amount.")
    return "allocated" if allocated_total_minor == check_amount_minor else "partially_allocated"


def validate_journal_lines(lines: list[JournalLine]) -> None:
    if len(lines) < 2:
        raise FinanceRuleError("A journal entry requires at least two lines.")
    debit_total = 0
    credit_total = 0
    currencies = set()
    for line in lines:
        debit = int(line.debit_minor or 0)
        credit = int(line.credit_minor or 0)
        if debit < 0 or credit < 0 or (debit and credit):
            raise FinanceRuleError("Each line must contain one non-negative debit or credit.")
        if debit == 0 and credit == 0:
            raise FinanceRuleError("Zero-value journal lines are not allowed.")
        debit_total += debit
        credit_total += credit
        currencies.add(line.currency)
    if len(currencies) != 1:
        raise FinanceRuleError("A journal entry cannot mix currencies.")
    if debit_total != credit_total:
        raise FinanceRuleError("Journal entry is not balanced.")


def post_journal_entry(entry_id: str) -> None:
    """Validate and post a draft entry atomically; posted entries are immutable here."""
    with session_scope() as db:
        entry = db.scalar(
            select(JournalEntry).where(JournalEntry.id == entry_id).with_for_update()
        )
        if entry is None:
            raise FinanceRuleError("Journal entry was not found.")
        if entry.status != "draft":
            raise FinanceRuleError("Only draft journal entries can be posted.")
        lines = list(db.scalars(
            select(JournalLine).where(JournalLine.journal_entry_id == entry_id)
        ))
        validate_journal_lines(lines)
        account_ids = {line.account_id for line in lines}
        valid_accounts = set(db.scalars(select(LedgerAccount.id).where(
            LedgerAccount.id.in_(account_ids),
            LedgerAccount.organization_id == entry.organization_id,
            LedgerAccount.is_active.is_(True),
        )))
        if valid_accounts != account_ids:
            raise FinanceRuleError("Every journal account must be active and belong to the same organization.")
        entry.status = "posted"
        entry.posted_at = datetime.now(timezone.utc)


def allocate_received_check(
    check_id: str,
    target_type: str,
    target_id: str,
    amount_minor: int,
    allocated_by: str | None = None,
    memo: str | None = None,
) -> str:
    """Allocate part of a received check from custody to a later settlement target."""
    amount = int(amount_minor)
    if amount <= 0:
        raise FinanceRuleError("Allocation amount must be positive.")
    if not target_type.strip() or not target_id.strip():
        raise FinanceRuleError("Allocation target type and identifier are required.")

    with session_scope() as db:
        check = db.scalar(
            select(TreasuryCheck).where(TreasuryCheck.id == check_id).with_for_update()
        )
        if check is None:
            raise FinanceRuleError("Treasury check was not found.")
        if check.direction != "received":
            raise FinanceRuleError("Only received checks can be allocated from custody.")
        if check.status not in {"in_custody", "deposited"}:
            raise FinanceRuleError("Only checks still held by the business can be allocated.")
        if check.allocation_status == "allocated":
            raise FinanceRuleError("This check has already been fully allocated.")
        already_allocated = int(db.scalar(select(
            func.coalesce(func.sum(TreasuryCheckAllocation.amount_minor), 0)
        ).where(TreasuryCheckAllocation.check_id == check_id)) or 0)
        if already_allocated + amount > int(check.amount_minor):
            raise FinanceRuleError("Allocation exceeds the remaining check balance.")

        allocation = TreasuryCheckAllocation(
            check_id=check_id,
            target_type=target_type.strip(),
            target_id=target_id.strip(),
            amount_minor=amount,
            allocated_by=allocated_by,
            memo=memo,
        )
        db.add(allocation)
        db.flush()
        new_allocated_total = already_allocated + amount
        previous_allocation_status = check.allocation_status
        check.allocation_status = _allocation_status(int(check.amount_minor), new_allocated_total)
        db.add(TreasuryCheckEvent(
            check_id=check.id, event_code="financial_allocation",
            from_status=check.status, to_status=check.status,
            from_allocation_status=previous_allocation_status,
            to_allocation_status=check.allocation_status,
            amount_minor=amount, actor_user_id=allocated_by, memo=memo,
        ))
        return allocation.id
