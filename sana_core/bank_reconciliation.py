"""Controlled bank-statement reconciliation against posted treasury journals."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from .db import session_scope
from .models import (
    AuditEvent,
    BankStatement,
    Branch,
    BankStatementLine,
    JournalEntry,
    JournalLine,
    LedgerAccount,
    TreasuryCheck,
    TreasuryCheckEvent,
)


class BankReconciliationError(ValueError):
    """A bank statement operation violates reconciliation rules."""


def _signed_event_amount(event: TreasuryCheckEvent, check: TreasuryCheck) -> int:
    amount = int(event.amount_minor or 0)
    if amount <= 0:
        raise BankReconciliationError("Treasury event has no positive amount.")
    signs = {
        ("received", "clear"): 1,
        ("issued", "issued_clear"): -1,
        ("received", "bounce"): -1,
        ("issued", "issued_bounce"): 1,
    }
    sign = signs.get((check.direction, event.event_code))
    if sign is None:
        raise BankReconciliationError("This treasury event is not eligible for bank reconciliation.")
    return sign * amount


def create_bank_statement(
    *,
    organization_id: str,
    ledger_account_id: str,
    statement_reference: str,
    statement_date: datetime,
    currency: str,
    opening_balance_minor: int,
    closing_balance_minor: int,
    branch_id: str | None = None,
    imported_by: str | None = None,
    memo: str | None = None,
) -> str:
    reference = statement_reference.strip()
    if not reference:
        raise BankReconciliationError("Statement reference is required.")
    with session_scope() as db:
        account = db.scalar(select(LedgerAccount).where(
            LedgerAccount.id == ledger_account_id,
            LedgerAccount.organization_id == organization_id,
            LedgerAccount.is_active.is_(True),
        ))
        if account is None or account.account_type != "asset":
            raise BankReconciliationError("Bank ledger account must be an active asset account in this organization.")
        if branch_id is not None:
            branch = db.get(Branch, branch_id)
            if branch is None or branch.organization_id != organization_id:
                raise BankReconciliationError("Statement branch must belong to the selected organization.")
        if account.currency != currency:
            raise BankReconciliationError("Statement currency must match the bank ledger account.")
        statement = BankStatement(
            organization_id=organization_id,
            branch_id=branch_id,
            ledger_account_id=ledger_account_id,
            statement_reference=reference,
            statement_date=statement_date,
            currency=currency,
            opening_balance_minor=int(opening_balance_minor),
            closing_balance_minor=int(closing_balance_minor),
            status="draft",
            imported_by=imported_by,
            memo=memo,
        )
        db.add(statement)
        db.flush()
        db.add(AuditEvent(
            organization_id=organization_id,
            actor_user_id=imported_by,
            event_code="finance.bank_statement.created",
            entity_type="bank_statement",
            entity_id=statement.id,
            details={"reference": reference, "currency": currency},
        ))
        return statement.id


def add_bank_statement_line(
    *,
    statement_id: str,
    line_number: int,
    transaction_date: datetime,
    description: str,
    amount_minor: int,
    currency: str,
    value_date: datetime | None = None,
    bank_reference: str | None = None,
    memo: str | None = None,
) -> str:
    if int(amount_minor) == 0:
        raise BankReconciliationError("Zero-value bank statement lines are not allowed.")
    if int(line_number) <= 0:
        raise BankReconciliationError("Statement line number must be positive.")
    if not description.strip():
        raise BankReconciliationError("Statement line description is required.")
    with session_scope() as db:
        statement = db.scalar(
            select(BankStatement).where(BankStatement.id == statement_id).with_for_update()
        )
        if statement is None or statement.status != "draft":
            raise BankReconciliationError("Only an existing draft statement accepts new lines.")
        if currency != statement.currency:
            raise BankReconciliationError("Statement line currency does not match the statement.")
        line = BankStatementLine(
            statement_id=statement_id,
            line_number=int(line_number),
            transaction_date=transaction_date,
            value_date=value_date,
            description=description.strip(),
            bank_reference=bank_reference,
            amount_minor=int(amount_minor),
            currency=currency,
            match_status="unmatched",
            memo=memo,
        )
        db.add(line)
        db.flush()
        return line.id


def suggest_bank_statement_matches(statement_id: str, date_tolerance_days: int = 5) -> list[dict]:
    """Return ranked candidates; suggestions never reconcile or mutate data."""
    with session_scope() as db:
        statement = db.get(BankStatement, statement_id)
        if statement is None:
            raise BankReconciliationError("Bank statement was not found.")
        lines = list(db.scalars(select(BankStatementLine).where(
            BankStatementLine.statement_id == statement_id,
            BankStatementLine.match_status == "unmatched",
        ).order_by(BankStatementLine.line_number)))
        joined = db.execute(
            select(TreasuryCheckEvent, TreasuryCheck, JournalEntry)
            .join(TreasuryCheck, TreasuryCheck.id == TreasuryCheckEvent.check_id)
            .join(JournalEntry, JournalEntry.id == TreasuryCheckEvent.accounting_journal_entry_id)
            .where(
                TreasuryCheck.organization_id == statement.organization_id,
                TreasuryCheckEvent.event_code.in_(
                    ["clear", "issued_clear", "bounce", "issued_bounce"]
                ),
                JournalEntry.status == "posted",
            )
        ).all()
        bank_posted_journals = set(db.scalars(select(JournalLine.journal_entry_id).where(
            JournalLine.account_id == statement.ledger_account_id
        )))
        results = []
        for line in lines:
            candidates = []
            for event, check, journal in joined:
                if journal.id not in bank_posted_journals:
                    continue
                if check.currency != line.currency:
                    continue
                try:
                    expected = _signed_event_amount(event, check)
                except BankReconciliationError:
                    continue
                if expected != int(line.amount_minor):
                    continue
                days = abs((line.transaction_date.date() - event.occurred_at.date()).days)
                if days > int(date_tolerance_days):
                    continue
                text_blob = f"{line.description} {line.bank_reference or ''}".casefold()
                exact_reference = check.check_number.casefold() in text_blob
                candidates.append({
                    "event_id": event.id,
                    "check_id": check.id,
                    "check_number": check.check_number,
                    "event_code": event.event_code,
                    "journal_entry_id": journal.id,
                    "amount_minor": expected,
                    "date_difference_days": days,
                    "reference_match": exact_reference,
                    "confidence": "high" if exact_reference else "review",
                })
            candidates.sort(key=lambda item: (not item["reference_match"], item["date_difference_days"]))
            results.append({"line_id": line.id, "line_number": line.line_number, "candidates": candidates})
        return results


def confirm_bank_statement_match(
    *,
    line_id: str,
    treasury_event_id: str,
    matched_by: str | None = None,
) -> str:
    with session_scope() as db:
        line = db.scalar(
            select(BankStatementLine).where(BankStatementLine.id == line_id).with_for_update()
        )
        if line is None or line.match_status != "unmatched":
            raise BankReconciliationError("Only an unmatched statement line can be reconciled.")
        statement = db.scalar(
            select(BankStatement).where(BankStatement.id == line.statement_id).with_for_update()
        )
        if statement is None or statement.status != "draft":
            raise BankReconciliationError("Statement is not open for reconciliation.")
        event = db.scalar(
            select(TreasuryCheckEvent).where(TreasuryCheckEvent.id == treasury_event_id).with_for_update()
        )
        if event is None:
            raise BankReconciliationError("Treasury event was not found.")
        already_matched_line = db.scalar(select(BankStatementLine.id).where(
            BankStatementLine.matched_treasury_event_id == event.id
        ))
        if already_matched_line is not None:
            raise BankReconciliationError("This treasury event is already matched to another bank line.")
        check = db.get(TreasuryCheck, event.check_id)
        if check is None or check.organization_id != statement.organization_id:
            raise BankReconciliationError("Treasury event belongs to another organization.")
        if event.accounting_journal_entry_id is None:
            raise BankReconciliationError("Treasury event must have a posted journal entry before bank matching.")
        journal = db.get(JournalEntry, event.accounting_journal_entry_id)
        if journal is None or journal.status != "posted":
            raise BankReconciliationError("Only a posted journal entry can be reconciled.")
        if check.currency != statement.currency or line.currency != statement.currency:
            raise BankReconciliationError("Check, statement and bank line currencies must match.")
        expected = _signed_event_amount(event, check)
        if expected != int(line.amount_minor):
            raise BankReconciliationError("Bank line signed amount does not match the treasury event.")
        account_ids = set(db.scalars(select(JournalLine.account_id).where(
            JournalLine.journal_entry_id == journal.id
        )))
        if statement.ledger_account_id not in account_ids:
            raise BankReconciliationError("Journal entry does not post to this statement's bank ledger account.")
        line.matched_treasury_event_id = event.id
        line.match_status = "matched"
        line.matched_at = datetime.now(timezone.utc)
        line.matched_by = matched_by
        db.add(AuditEvent(
            organization_id=statement.organization_id,
            actor_user_id=matched_by,
            event_code="finance.bank_statement.line_matched",
            entity_type="bank_statement_line",
            entity_id=line.id,
            details={"treasury_event_id": event.id, "journal_entry_id": journal.id},
        ))
        return line.id


def ignore_bank_statement_line(
    *,
    line_id: str,
    reason: str,
    actor_user_id: str | None = None,
) -> str:
    explanation = reason.strip()
    if not explanation:
        raise BankReconciliationError("A reason is required to ignore a bank statement line.")
    with session_scope() as db:
        line = db.scalar(
            select(BankStatementLine).where(BankStatementLine.id == line_id).with_for_update()
        )
        if line is None or line.match_status != "unmatched":
            raise BankReconciliationError("Only an unmatched statement line can be ignored.")
        statement = db.scalar(
            select(BankStatement).where(BankStatement.id == line.statement_id).with_for_update()
        )
        if statement is None or statement.status != "draft":
            raise BankReconciliationError("Statement is not open for reconciliation.")
        line.match_status = "ignored"
        line.memo = f"{line.memo or ''}\nIgnored: {explanation}".strip()
        db.add(AuditEvent(
            organization_id=statement.organization_id,
            actor_user_id=actor_user_id,
            event_code="finance.bank_statement.line_ignored",
            entity_type="bank_statement_line",
            entity_id=line.id,
            details={"reason": explanation},
        ))
        return line.id


def finalize_bank_statement(
    statement_id: str,
    reconciled_by: str | None = None,
) -> str:
    with session_scope() as db:
        statement = db.scalar(
            select(BankStatement).where(BankStatement.id == statement_id).with_for_update()
        )
        if statement is None:
            raise BankReconciliationError("Bank statement was not found.")
        if statement.status != "draft":
            raise BankReconciliationError("Only a draft bank statement can be finalized.")
        lines = list(db.scalars(select(BankStatementLine).where(
            BankStatementLine.statement_id == statement_id
        )))
        if not lines:
            raise BankReconciliationError("An empty bank statement cannot be finalized.")
        if any(line.match_status not in {"matched", "ignored"} for line in lines):
            raise BankReconciliationError("Every bank statement line must be matched or explicitly ignored.")
        calculated_closing = int(statement.opening_balance_minor) + sum(
            int(line.amount_minor) for line in lines
        )
        if calculated_closing != int(statement.closing_balance_minor):
            raise BankReconciliationError("Opening balance plus statement movements does not equal closing balance.")
        statement.status = "reconciled"
        statement.reconciled_at = datetime.now(timezone.utc)
        statement.reconciled_by = reconciled_by
        db.add(AuditEvent(
            organization_id=statement.organization_id,
            actor_user_id=reconciled_by,
            event_code="finance.bank_statement.reconciled",
            entity_type="bank_statement",
            entity_id=statement.id,
            details={
                "line_count": len(lines),
                "opening_balance_minor": int(statement.opening_balance_minor),
                "movement_total_minor": sum(int(line.amount_minor) for line in lines),
                "closing_balance_minor": calculated_closing,
            },
        ))
        return statement.id
