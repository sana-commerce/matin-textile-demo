"""Standalone third-party obligation recognition and accounting services."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select

from .db import session_scope
from .models import (
    AuditEvent, JournalEntry, JournalLine, LedgerAccount, Person,
    ThirdPartyAccountingRule, ThirdPartyObligation, ThirdPartyPayeeAccount,
)


class ThirdPartyObligationError(ValueError):
    """A standalone third-party liability violates a finance rule."""


def configure_third_party_accounting_rule(
    *,
    organization_id: str,
    currency: str,
    accounts_payable_account_id: str,
    expense_account_id: str,
) -> str:
    """Configure liability and expense accounts for one organization/currency."""
    code = currency.strip().upper()
    if not code or accounts_payable_account_id == expense_account_id:
        raise ThirdPartyObligationError("Currency and two distinct ledger accounts are required.")
    with session_scope() as db:
        accounts = list(db.scalars(select(LedgerAccount).where(
            LedgerAccount.id.in_({accounts_payable_account_id, expense_account_id}),
            LedgerAccount.organization_id == organization_id,
            LedgerAccount.is_active.is_(True),
        ).with_for_update()))
        mapped = {account.id: account for account in accounts}
        if len(mapped) != 2:
            raise ThirdPartyObligationError("Both accounts must be active and belong to this organization.")
        payable = mapped[accounts_payable_account_id]
        expense = mapped[expense_account_id]
        if payable.account_type != "liability" or expense.account_type != "expense":
            raise ThirdPartyObligationError("The payable account must be a liability and the expense account an expense.")
        if payable.currency != code or expense.currency != code:
            raise ThirdPartyObligationError("Both ledger accounts must use the obligation currency.")
        rule = db.scalar(select(ThirdPartyAccountingRule).where(
            ThirdPartyAccountingRule.organization_id == organization_id,
            ThirdPartyAccountingRule.currency == code,
        ).with_for_update())
        if rule is None:
            rule = ThirdPartyAccountingRule(
                organization_id=organization_id,
                currency=code,
                accounts_payable_account_id=accounts_payable_account_id,
                expense_account_id=expense_account_id,
                is_active=True,
            )
            db.add(rule)
        else:
            rule.accounts_payable_account_id = accounts_payable_account_id
            rule.expense_account_id = expense_account_id
            rule.is_active = True
        db.flush()
        return rule.id


def create_third_party_payee_account(
    *,
    organization_id: str,
    person_id: str,
    account_code: str,
    memo: str | None = None,
) -> str:
    """Create an organization-owned payee relationship around a shared person identity."""
    code = account_code.strip()
    if not code:
        raise ThirdPartyObligationError("Payee account code is required.")
    with session_scope() as db:
        person = db.scalar(select(Person).where(
            Person.id == person_id, Person.is_active.is_(True)
        ))
        if person is None:
            raise ThirdPartyObligationError("Payee person was not found or is inactive.")
        account = ThirdPartyPayeeAccount(
            organization_id=organization_id,
            person_id=person_id,
            account_code=code,
            is_active=True,
            memo=memo,
        )
        db.add(account)
        db.flush()
        db.add(AuditEvent(
            organization_id=organization_id,
            event_code="finance.third_party_payee.created",
            entity_type="third_party_payee_account",
            entity_id=account.id,
            details={"person_id": person_id, "account_code": code},
        ))
        return account.id


def create_third_party_obligation(
    *,
    organization_id: str,
    payee_account_id: str,
    obligation_no: str,
    description: str,
    issue_date: datetime,
    due_date: datetime,
    currency: str,
    total_minor: int,
    source_type: str | None = None,
    source_id: str | None = None,
    created_by: str | None = None,
    memo: str | None = None,
) -> str:
    """Create a draft liability without inventing a supplier purchase invoice."""
    number = obligation_no.strip()
    details = description.strip()
    code = currency.strip().upper()
    if not number or not details or not code:
        raise ThirdPartyObligationError("Obligation number, description and currency are required.")
    if not isinstance(total_minor, int) or isinstance(total_minor, bool) or total_minor <= 0:
        raise ThirdPartyObligationError("Obligation amount must be a positive integer minor-unit amount.")
    if not isinstance(issue_date, datetime) or not isinstance(due_date, datetime):
        raise ThirdPartyObligationError("Issue and due dates must be datetime values.")
    if issue_date.tzinfo is None or due_date.tzinfo is None:
        raise ThirdPartyObligationError("Issue and due dates must include an explicit timezone.")
    if due_date < issue_date:
        raise ThirdPartyObligationError("Due date cannot be earlier than the issue date.")
    with session_scope() as db:
        payee = db.scalar(select(ThirdPartyPayeeAccount).where(
            ThirdPartyPayeeAccount.id == payee_account_id,
            ThirdPartyPayeeAccount.organization_id == organization_id,
            ThirdPartyPayeeAccount.is_active.is_(True),
        ).with_for_update())
        if payee is None:
            raise ThirdPartyObligationError("Payee account was not found in this organization or is inactive.")
        obligation = ThirdPartyObligation(
            organization_id=organization_id,
            payee_account_id=payee_account_id,
            obligation_no=number,
            description=details,
            source_type=source_type.strip() if source_type else None,
            source_id=source_id.strip() if source_id else None,
            issue_date=issue_date,
            due_date=due_date,
            currency=code,
            total_minor=total_minor,
            status="draft",
            created_by=created_by,
            memo=memo,
        )
        db.add(obligation)
        db.flush()
        db.add(AuditEvent(
            organization_id=organization_id,
            actor_user_id=created_by,
            event_code="finance.third_party_obligation.created",
            entity_type="third_party_obligation",
            entity_id=obligation.id,
            details={
                "obligation_no": number,
                "payee_account_id": payee_account_id,
                "currency": code,
                "total_minor": total_minor,
                "source_type": source_type,
                "source_id": source_id,
            },
        ))
        return obligation.id


def post_third_party_obligation(
    obligation_id: str,
    posted_by: str | None = None,
) -> str:
    """Post a standalone obligation as a balanced expense-to-payables journal."""
    with session_scope() as db:
        obligation = db.scalar(select(ThirdPartyObligation).where(
            ThirdPartyObligation.id == obligation_id,
        ).with_for_update())
        if obligation is None:
            raise ThirdPartyObligationError("Third-party obligation was not found.")
        if obligation.accounting_journal_entry_id:
            return obligation.accounting_journal_entry_id
        if obligation.status != "draft":
            raise ThirdPartyObligationError("Only draft third-party obligations can be posted.")
        payee_account = db.scalar(select(ThirdPartyPayeeAccount).where(
            ThirdPartyPayeeAccount.id == obligation.payee_account_id,
            ThirdPartyPayeeAccount.organization_id == obligation.organization_id,
            ThirdPartyPayeeAccount.is_active.is_(True),
        ).with_for_update())
        if payee_account is None:
            raise ThirdPartyObligationError("The obligation payee account is inactive or unavailable.")
        payee = db.get(Person, payee_account.person_id)
        if payee is None or not payee.is_active:
            raise ThirdPartyObligationError("The obligation payee identity is inactive or unavailable.")
        rule = db.scalar(select(ThirdPartyAccountingRule).where(
            ThirdPartyAccountingRule.organization_id == obligation.organization_id,
            ThirdPartyAccountingRule.currency == obligation.currency,
            ThirdPartyAccountingRule.is_active.is_(True),
        ).with_for_update())
        if rule is None:
            raise ThirdPartyObligationError("Configure third-party payable accounting accounts before posting.")
        account_ids = {rule.accounts_payable_account_id, rule.expense_account_id}
        accounts = {account.id: account for account in db.scalars(select(LedgerAccount).where(
            LedgerAccount.id.in_(account_ids),
            LedgerAccount.organization_id == obligation.organization_id,
            LedgerAccount.is_active.is_(True),
        ))}
        if set(accounts) != account_ids:
            raise ThirdPartyObligationError("Mapped ledger accounts must be active and belong to this organization.")
        payable = accounts[rule.accounts_payable_account_id]
        expense = accounts[rule.expense_account_id]
        if payable.account_type != "liability" or expense.account_type != "expense":
            raise ThirdPartyObligationError("The configured accounts have invalid accounting types.")
        if payable.currency != obligation.currency or expense.currency != obligation.currency:
            raise ThirdPartyObligationError("Mapped ledger account currencies must match the obligation.")

        entry = JournalEntry(
            organization_id=obligation.organization_id,
            entry_no=f"TP-{obligation.id}",
            entry_date=obligation.issue_date,
            description=f"Third-party obligation {obligation.obligation_no}",
            status="draft",
            source_type="third_party_obligation",
            source_id=obligation.id,
            created_by=posted_by,
        )
        db.add(entry)
        db.flush()
        db.add_all([
            JournalLine(
                journal_entry_id=entry.id,
                account_id=expense.id,
                description=obligation.description,
                debit_minor=obligation.total_minor,
                credit_minor=0,
                currency=obligation.currency,
            ),
            JournalLine(
                journal_entry_id=entry.id,
                account_id=payable.id,
                description=f"Payable to {payee.display_name}",
                debit_minor=0,
                credit_minor=obligation.total_minor,
                currency=obligation.currency,
            ),
        ])
        entry.status = "posted"
        entry.posted_at = datetime.now(timezone.utc)
        obligation.accounting_journal_entry_id = entry.id
        obligation.status = "posted"
        db.add(AuditEvent(
            organization_id=obligation.organization_id,
            actor_user_id=posted_by,
            event_code="finance.third_party_obligation.posted",
            entity_type="third_party_obligation",
            entity_id=obligation.id,
            details={
                "journal_entry_id": entry.id,
                "total_minor": obligation.total_minor,
                "currency": obligation.currency,
            },
        ))
        return entry.id
