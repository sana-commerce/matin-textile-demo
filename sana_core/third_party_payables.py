"""Standalone third-party obligation recognition and accounting services."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select

from .db import session_scope
from .models import (
    AuditEvent, JournalEntry, JournalLine, LedgerAccount, Person,
    ThirdPartyAccountingRule, ThirdPartyObligation, ThirdPartyPayeeAccount,
    ThirdPartyPayment, ThirdPartyPaymentAllocation, TreasuryCheck, SupplierPayment,
)


class ThirdPartyObligationError(ValueError):
    """A standalone third-party liability violates a finance rule."""


def configure_third_party_accounting_rule(
    *,
    organization_id: str,
    currency: str,
    accounts_payable_account_id: str,
    expense_account_id: str,
    cash_account_id: str | None = None,
    bank_account_id: str | None = None,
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
        settlement_ids = {value for value in (cash_account_id, bank_account_id) if value}
        settlement_accounts = list(db.scalars(select(LedgerAccount).where(
            LedgerAccount.id.in_(settlement_ids),
            LedgerAccount.organization_id == organization_id,
            LedgerAccount.is_active.is_(True),
            LedgerAccount.currency == code,
        ).with_for_update())) if settlement_ids else []
        if len(settlement_accounts) != len(settlement_ids) or settlement_ids.intersection({
            accounts_payable_account_id, expense_account_id
        }):
            raise ThirdPartyObligationError("Cash/bank accounts must be active, distinct, and match organization/currency.")
        if any(account.account_type != "asset" for account in settlement_accounts):
            raise ThirdPartyObligationError("Cash and bank settlement accounts must be asset accounts.")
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
                cash_account_id=cash_account_id,
                bank_account_id=bank_account_id,
                is_active=True,
            )
            db.add(rule)
        else:
            rule.accounts_payable_account_id = accounts_payable_account_id
            rule.expense_account_id = expense_account_id
            rule.cash_account_id = cash_account_id
            rule.bank_account_id = bank_account_id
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



def _third_party_paid_amount(db, obligation_id: str) -> int:
    from sqlalchemy import func
    value = db.scalar(
        select(func.coalesce(func.sum(ThirdPartyPaymentAllocation.amount_minor), 0))
        .join(ThirdPartyPayment, ThirdPartyPayment.id == ThirdPartyPaymentAllocation.payment_id)
        .where(
            ThirdPartyPaymentAllocation.obligation_id == obligation_id,
            ThirdPartyPayment.status == "posted",
        )
    )
    return int(value or 0)





def _third_party_reserved_amount(db, obligation_id: str) -> int:
    from sqlalchemy import func
    value = db.scalar(
        select(func.coalesce(func.sum(ThirdPartyPaymentAllocation.amount_minor), 0))
        .join(ThirdPartyPayment, ThirdPartyPayment.id == ThirdPartyPaymentAllocation.payment_id)
        .where(
            ThirdPartyPaymentAllocation.obligation_id == obligation_id,
            ThirdPartyPayment.status == "pending_clear",
        )
    )
    return int(value or 0)


def pay_third_party_obligations(
    *,
    organization_id: str,
    payee_account_id: str,
    payment_no: str,
    payment_date: datetime,
    method: str,
    allocations: list[dict],
    created_by: str | None = None,
    memo: str | None = None,
) -> str:
    """Post a cash/bank settlement across one or more obligations for one payee."""
    if method not in {"cash", "bank_transfer"} or not allocations:
        raise ThirdPartyObligationError("Payment method must be cash or bank_transfer and at least one allocation is required.")
    number = (payment_no or "").strip()
    if not number:
        raise ThirdPartyObligationError("Payment number is required.")
    if not isinstance(payment_date, datetime) or payment_date.tzinfo is None:
        raise ThirdPartyObligationError("Payment date must include an explicit timezone.")
    obligation_ids = [item.get("obligation_id") for item in allocations]
    if any(not value for value in obligation_ids) or len(set(obligation_ids)) != len(obligation_ids):
        raise ThirdPartyObligationError("Each obligation may appear only once in a payment.")
    amounts = []
    for item in allocations:
        amount = item.get("amount_minor")
        if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
            raise ThirdPartyObligationError("Each payment allocation must be a positive integer minor-unit amount.")
        amounts.append(amount)
    with session_scope() as db:
        payee = db.scalar(select(ThirdPartyPayeeAccount).where(
            ThirdPartyPayeeAccount.id == payee_account_id,
            ThirdPartyPayeeAccount.organization_id == organization_id,
            ThirdPartyPayeeAccount.is_active.is_(True),
        ).with_for_update())
        if payee is None:
            raise ThirdPartyObligationError("Active payee account was not found in this organization.")
        obligations = list(db.scalars(select(ThirdPartyObligation).where(
            ThirdPartyObligation.id.in_(obligation_ids),
            ThirdPartyObligation.organization_id == organization_id,
            ThirdPartyObligation.payee_account_id == payee_account_id,
            ThirdPartyObligation.status.in_({"posted", "partially_paid"}),
        ).order_by(ThirdPartyObligation.id).with_for_update()))
        by_id = {item.id: item for item in obligations}
        if len(by_id) != len(obligation_ids):
            raise ThirdPartyObligationError("Every allocation must target an open posted obligation for this payee.")
        currency = obligations[0].currency
        if any(item.currency != currency for item in obligations):
            raise ThirdPartyObligationError("A payment cannot mix obligation currencies.")
        rule = db.scalar(select(ThirdPartyAccountingRule).where(
            ThirdPartyAccountingRule.organization_id == organization_id,
            ThirdPartyAccountingRule.currency == currency,
            ThirdPartyAccountingRule.is_active.is_(True),
        ).with_for_update())
        if rule is None:
            raise ThirdPartyObligationError("Third-party accounting rule is not configured.")
        cash_id = rule.cash_account_id if method == "cash" else rule.bank_account_id
        if not cash_id:
            raise ThirdPartyObligationError("Configure the matching cash/bank account before settlement.")
        account_ids = {rule.accounts_payable_account_id, cash_id}
        accounts = {account.id: account for account in db.scalars(select(LedgerAccount).where(
            LedgerAccount.id.in_(account_ids),
            LedgerAccount.organization_id == organization_id,
            LedgerAccount.is_active.is_(True),
        ).with_for_update())}
        if set(accounts) != account_ids:
            raise ThirdPartyObligationError("Payables and settlement accounts must be active in this organization.")
        payable, cash = accounts[rule.accounts_payable_account_id], accounts[cash_id]
        if payable.account_type != "liability" or cash.account_type != "asset":
            raise ThirdPartyObligationError("Payment requires a liability account and an asset settlement account.")
        if payable.currency != currency or cash.currency != currency:
            raise ThirdPartyObligationError("Settlement account currencies must match the obligations.")
        total = sum(amounts)
        for item, amount in zip(allocations, amounts):
            obligation = by_id[item["obligation_id"]]
            already_paid = _third_party_paid_amount(db, obligation.id)
            reserved = _third_party_reserved_amount(db, obligation.id)
            if already_paid + reserved + amount > int(obligation.total_minor):
                raise ThirdPartyObligationError("Payment exceeds an obligation's outstanding balance.")
        payment = ThirdPartyPayment(
            organization_id=organization_id,
            payee_account_id=payee_account_id,
            payment_no=number,
            payment_date=payment_date,
            amount_minor=total,
            currency=currency,
            method=method,
            status="posted",
            created_by=created_by,
            memo=memo,
        )
        db.add(payment)
        db.flush()
        for item, amount in zip(allocations, amounts):
            db.add(ThirdPartyPaymentAllocation(
                payment_id=payment.id,
                obligation_id=item["obligation_id"],
                amount_minor=amount,
            ))
        db.flush()
        entry = JournalEntry(
            organization_id=organization_id,
            entry_no=f"TPP-{number}",
            entry_date=payment_date,
            description=f"Third-party payment {number}",
            status="draft",
            source_type="third_party_payment",
            source_id=payment.id,
            created_by=created_by,
        )
        db.add(entry)
        db.flush()
        db.add_all([
            JournalLine(
                journal_entry_id=entry.id,
                account_id=payable.id,
                description="Reduce third-party payable",
                debit_minor=total,
                credit_minor=0,
                currency=currency,
            ),
            JournalLine(
                journal_entry_id=entry.id,
                account_id=cash.id,
                description="Cash/bank settlement",
                debit_minor=0,
                credit_minor=total,
                currency=currency,
            ),
        ])
        entry.status = "posted"
        entry.posted_at = datetime.now(timezone.utc)
        payment.accounting_journal_entry_id = entry.id
        for obligation in obligations:
            paid = _third_party_paid_amount(db, obligation.id)
            obligation.status = "paid" if paid >= int(obligation.total_minor) else "partially_paid"
        db.add(AuditEvent(
            organization_id=organization_id,
            actor_user_id=created_by,
            event_code="finance.third_party_payment.posted",
            entity_type="third_party_payment",
            entity_id=payment.id,
            details={
                "payee_account_id": payee_account_id,
                "amount_minor": total,
                "currency": currency,
                "method": method,
                "allocations": allocations,
                "journal_entry_id": entry.id,
            },
        ))
        return payment.id



def schedule_third_party_check_payment(
    *,
    organization_id: str,
    payee_account_id: str,
    payment_no: str,
    check_id: str,
    allocations: list[dict],
    created_by: str | None = None,
    memo: str | None = None,
) -> str:
    """Reserve third-party obligations against a prepared outgoing check; do not settle until bank clearance."""
    number = (payment_no or "").strip()
    if not number or not allocations:
        raise ThirdPartyObligationError("Payment number and at least one obligation allocation are required.")
    obligation_ids = [item.get("obligation_id") for item in allocations]
    if any(not value for value in obligation_ids) or len(set(obligation_ids)) != len(obligation_ids):
        raise ThirdPartyObligationError("Each obligation may appear only once.")
    amounts = [item.get("amount_minor") for item in allocations]
    if any(not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0 for amount in amounts):
        raise ThirdPartyObligationError("Each allocation must be a positive integer minor-unit amount.")
    with session_scope() as db:
        payee = db.scalar(select(ThirdPartyPayeeAccount).where(
            ThirdPartyPayeeAccount.id == payee_account_id,
            ThirdPartyPayeeAccount.organization_id == organization_id,
            ThirdPartyPayeeAccount.is_active.is_(True),
        ).with_for_update())
        check = db.scalar(select(TreasuryCheck).where(
            TreasuryCheck.id == check_id,
            TreasuryCheck.organization_id == organization_id,
        ).with_for_update())
        if payee is None or check is None:
            raise ThirdPartyObligationError("Payee or outgoing check was not found.")
        if check.direction != "issued" or check.status != "prepared":
            raise ThirdPartyObligationError("Only a prepared outgoing check can be scheduled.")
        person = db.get(Person, payee.person_id)
        if person is None or not person.is_active:
            raise ThirdPartyObligationError("The payee identity is inactive or unavailable.")
        if check.issued_to_person_id and check.issued_to_person_id != person.id:
            raise ThirdPartyObligationError("Outgoing check beneficiary must match the third-party payee.")
        if db.scalar(select(ThirdPartyPayment.id).where(
            ThirdPartyPayment.treasury_check_id == check.id
        )) or db.scalar(select(SupplierPayment.id).where(
            SupplierPayment.treasury_check_id == check.id
        )):
            raise ThirdPartyObligationError("This outgoing check is already linked to another payable payment.")
        obligations = list(db.scalars(select(ThirdPartyObligation).where(
            ThirdPartyObligation.id.in_(obligation_ids),
            ThirdPartyObligation.organization_id == organization_id,
            ThirdPartyObligation.payee_account_id == payee_account_id,
            ThirdPartyObligation.status.in_({"posted", "partially_paid"}),
        ).order_by(ThirdPartyObligation.id).with_for_update()))
        by_id = {item.id: item for item in obligations}
        if len(by_id) != len(obligation_ids):
            raise ThirdPartyObligationError("Every allocation must target an open obligation for this payee.")
        currency = obligations[0].currency
        if check.currency != currency or any(item.currency != currency for item in obligations):
            raise ThirdPartyObligationError("Check and all obligations must use the same currency.")
        total = sum(amounts)
        if total != int(check.amount_minor):
            raise ThirdPartyObligationError("Obligation allocations must exactly equal the outgoing check amount.")
        for obligation_id, amount in zip(obligation_ids, amounts):
            obligation = by_id[obligation_id]
            paid = _third_party_paid_amount(db, obligation_id)
            reserved = _third_party_reserved_amount(db, obligation_id)
            if paid + reserved + amount > int(obligation.total_minor):
                raise ThirdPartyObligationError("Check reservation exceeds an obligation's unreserved balance.")
        payment = ThirdPartyPayment(
            organization_id=organization_id,
            payee_account_id=payee_account_id,
            payment_no=number,
            payment_date=datetime.now(timezone.utc),
            amount_minor=total,
            currency=currency,
            method="issued_check",
            treasury_check_id=check.id,
            status="pending_clear",
            created_by=created_by,
            memo=memo,
        )
        db.add(payment)
        db.flush()
        for obligation_id, amount in zip(obligation_ids, amounts):
            db.add(ThirdPartyPaymentAllocation(
                payment_id=payment.id,
                obligation_id=obligation_id,
                amount_minor=amount,
            ))
        db.add(AuditEvent(
            organization_id=organization_id,
            actor_user_id=created_by,
            event_code="finance.third_party_check_payment.scheduled",
            entity_type="third_party_payment",
            entity_id=payment.id,
            details={
                "treasury_check_id": check.id,
                "amount_minor": total,
                "currency": currency,
                "status": "pending_clear",
            },
        ))
        return payment.id
