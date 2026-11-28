"""Shared fiscal calendar and open-period resolution for accounting postings."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import hashlib
import json

import jdatetime
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from .db import session_scope
from .models import (
    AuditEvent, BankStatement, Currency, ExchangeRate, FiscalCalendar, FiscalPeriod,
    JournalEntry, JournalLine, LedgerAccount, Organization, OrganizationFinancialSettings,
    PeriodCloseRun, PeriodReopenEvent, new_id,
)


class FiscalPeriodError(ValueError):
    """A journal posting does not belong to an eligible fiscal period."""


def _local_date(value: datetime, timezone_name: str) -> date:
    if value.tzinfo is None or value.utcoffset() is None:
        value = value.replace(tzinfo=timezone.utc)
    try:
        zone = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise FiscalPeriodError(f"Unknown fiscal calendar timezone: {timezone_name}") from exc
    return value.astimezone(zone).date()


def _month_bounds(calendar_type: str, year: int, month: int) -> tuple[date, date, int, int]:
    if calendar_type == "jalali":
        start_j = jdatetime.date(year, month, 1)
        if month == 12:
            next_j = jdatetime.date(year + 1, 1, 1)
        else:
            next_j = jdatetime.date(year, month + 1, 1)
        start = start_j.togregorian()
        end = next_j.togregorian() - timedelta(days=1)
    else:
        start = date(year, month, 1)
        if month == 12:
            next_start = date(year + 1, 1, 1)
        else:
            next_start = date(year, month + 1, 1)
        end = next_start - timedelta(days=1)
    return start, end, year, month


def _calendar_month(value: date, calendar_type: str) -> tuple[int, int]:
    if calendar_type == "jalali":
        converted = jdatetime.date.fromgregorian(date=value)
        return converted.year, converted.month
    return value.year, value.month


def _shift_month(year: int, month: int, amount: int) -> tuple[int, int]:
    serial = year * 12 + (month - 1) + amount
    return serial // 12, serial % 12 + 1


def _build_month_periods(
    calendar: FiscalCalendar, start_date: date, end_date: date
) -> list[FiscalPeriod]:
    start_year, start_month = _calendar_month(start_date, calendar.calendar_type)
    end_year, end_month = _calendar_month(end_date, calendar.calendar_type)
    result: list[FiscalPeriod] = []
    year, month = start_year, start_month
    while (year, month) <= (end_year, end_month):
        start, end, _, _ = _month_bounds(calendar.calendar_type, year, month)
        result.append(FiscalPeriod(
            id=new_id(),
            organization_id=calendar.organization_id,
            calendar_id=calendar.id,
            period_code=f"{year:04d}-{month:02d}",
            name=f"{year:04d}-{month:02d}",
            title=f"{year:04d}-{month:02d}",
            period_type="monthly",
            start_date=start,
            end_date=end,
            status="open",
            version=1,
        ))
        year, month = _shift_month(year, month, 1)
    return result


def _new_default_calendar(session: Session, organization_id: str, effective_date: date) -> FiscalCalendar:
    organization = session.get(Organization, organization_id)
    if organization is None:
        raise FiscalPeriodError("The journal organization does not exist.")
    is_persian = (organization.default_locale or "").lower().startswith("fa")
    calendar = FiscalCalendar(
        id=new_id(),
        organization_id=organization_id,
        code="default",
        name="تقویم مالی اصلی" if is_persian else "Default fiscal calendar",
        calendar_type="jalali" if is_persian else "gregorian",
        timezone_name="Asia/Tehran" if is_persian else "UTC",
        is_default=True,
        is_active=True,
    )
    session.add(calendar)
    start = effective_date - timedelta(days=365 * 10)
    end = effective_date + timedelta(days=365 * 10)
    session.add_all(_build_month_periods(calendar, start, end))
    return calendar


def resolve_fiscal_period(
    session: Session,
    *,
    organization_id: str,
    effective_at: datetime,
    fiscal_period_id: str | None = None,
    require_open: bool = True,
) -> FiscalPeriod:
    """Resolve and lock the open period covering a journal's effective date.

    A missing calendar is initialized with a rolling decade of monthly periods.
    Once a calendar exists, gaps or closed periods fail closed instead of silently
    moving a transaction into a different accounting month.
    """
    if not isinstance(effective_at, datetime):
        raise FiscalPeriodError("Journal effective date must be a datetime.")

    if fiscal_period_id:
        period = session.scalar(select(FiscalPeriod).where(
            FiscalPeriod.id == fiscal_period_id,
            FiscalPeriod.organization_id == organization_id,
        ).with_for_update(read=True))
        if period is None:
            raise FiscalPeriodError("The selected fiscal period does not belong to this organization.")
        calendar = session.get(FiscalCalendar, period.calendar_id)
        if calendar is None or not calendar.is_active or calendar.organization_id != organization_id:
            raise FiscalPeriodError("The selected fiscal calendar is inactive or belongs to another organization.")
        effective_date = _local_date(effective_at, calendar.timezone_name)
        if not (period.start_date <= effective_date <= period.end_date):
            raise FiscalPeriodError("Journal date is outside the selected fiscal period.")
        if require_open and period.status not in {"open", "reopened"}:
            raise FiscalPeriodError(f"Fiscal period {period.period_code} is {period.status}; posting is blocked.")
        return period

    calendar = next((
        row for row in session.new
        if isinstance(row, FiscalCalendar)
        and row.organization_id == organization_id
        and row.is_default and row.is_active
    ), None)
    if calendar is None:
        calendar = session.scalar(select(FiscalCalendar).where(
            FiscalCalendar.organization_id == organization_id,
            FiscalCalendar.is_default.is_(True),
            FiscalCalendar.is_active.is_(True),
        ).with_for_update(read=True))
    if calendar is None:
        organization = session.get(Organization, organization_id)
        if organization is None:
            raise FiscalPeriodError("The journal organization does not exist.")
        timezone_name = "Asia/Tehran" if (organization.default_locale or "").lower().startswith("fa") else "UTC"
        effective_date = _local_date(effective_at, timezone_name)
        calendar = _new_default_calendar(session, organization_id, effective_date)

    effective_date = _local_date(effective_at, calendar.timezone_name)
    new_periods = [
        row for row in session.new
        if isinstance(row, FiscalPeriod) and row.calendar_id == calendar.id
    ]
    period = next((
        row for row in new_periods
        if row.start_date <= effective_date <= row.end_date
    ), None)
    if period is None:
        period = session.scalar(select(FiscalPeriod).where(
            FiscalPeriod.calendar_id == calendar.id,
            FiscalPeriod.organization_id == organization_id,
            FiscalPeriod.start_date <= effective_date,
            FiscalPeriod.end_date >= effective_date,
        ).with_for_update(read=True))

    if period is None:
        existing = list(session.scalars(select(FiscalPeriod).where(
            FiscalPeriod.calendar_id == calendar.id
        ).order_by(FiscalPeriod.start_date)))
        if not existing:
            raise FiscalPeriodError("The active fiscal calendar has no periods.")
        if effective_date > existing[-1].end_date:
            extension = _build_month_periods(
                calendar, existing[-1].end_date + timedelta(days=1),
                effective_date + timedelta(days=365 * 5),
            )
        elif effective_date < existing[0].start_date:
            extension = _build_month_periods(
                calendar, effective_date - timedelta(days=365 * 5),
                existing[0].start_date - timedelta(days=1),
            )
        else:
            raise FiscalPeriodError("The fiscal calendar has a gap for the journal date.")
        session.add_all(extension)
        period = next((row for row in extension if row.start_date <= effective_date <= row.end_date), None)

    if period is None:
        raise FiscalPeriodError("Fiscal period for the journal date is missing.")
    if require_open and period.status not in {"open", "reopened"}:
        raise FiscalPeriodError(f"Fiscal period for the journal date is {period.status}; posting is blocked.")
    return period


def _require_period_permission(actor_user_id: str | None, organization_id: str, permission_code: str) -> None:
    from .security import has_permission

    if not actor_user_id or not has_permission(actor_user_id, organization_id, permission_code):
        raise FiscalPeriodError(f"Missing required permission: {permission_code}")


def soft_close_fiscal_period(
    fiscal_period_id: str,
    *,
    actor_user_id: str,
    reason: str,
) -> None:
    """Stop ordinary postings while the finance team completes close checks."""
    if not reason or not reason.strip():
        raise FiscalPeriodError("A reason is required for soft-closing a fiscal period.")
    with session_scope() as db:
        period = db.get(FiscalPeriod, fiscal_period_id)
        if period is None:
            raise FiscalPeriodError("Fiscal period was not found.")
        organization_id = period.organization_id
    _require_period_permission(actor_user_id, organization_id, "fiscal_period.soft_close")
    with session_scope() as db:
        period = db.scalar(select(FiscalPeriod).where(
            FiscalPeriod.id == fiscal_period_id
        ).with_for_update())
        if period is None or period.organization_id != organization_id:
            raise FiscalPeriodError("Fiscal period was not found in this organization.")
        if period.status != "open":
            raise FiscalPeriodError("Only an open fiscal period can be soft-closed.")
        period.status = "soft_close"
        db.add(AuditEvent(
            organization_id=organization_id,
            actor_user_id=actor_user_id,
            event_code="finance.fiscal_period.soft_closed",
            entity_type="fiscal_period",
            entity_id=period.id,
            details={"reason": reason.strip(), "period_code": period.period_code},
        ))


def _period_close_snapshot(db: Session, period: FiscalPeriod) -> tuple[dict, list[dict]]:
    """Build hard close checks and a deterministic account/currency trial balance."""
    draft_count = int(db.scalar(select(func.count(JournalEntry.id)).where(
        JournalEntry.fiscal_period_id == period.id,
        JournalEntry.status == "draft",
    )) or 0)

    posted_ids = set(db.scalars(select(JournalEntry.id).where(
        JournalEntry.fiscal_period_id == period.id,
        JournalEntry.status == "posted",
    )))
    line_entry_ids = set(db.scalars(select(JournalLine.journal_entry_id).join(
        JournalEntry, JournalEntry.id == JournalLine.journal_entry_id
    ).where(
        JournalEntry.fiscal_period_id == period.id,
        JournalEntry.status == "posted",
    ).distinct()))
    missing_lines = sorted(posted_ids - line_entry_ids)

    journal_totals = db.execute(
        select(
            JournalEntry.id,
            JournalLine.currency,
            func.coalesce(func.sum(JournalLine.debit_minor), 0),
            func.coalesce(func.sum(JournalLine.credit_minor), 0),
        ).join(JournalLine, JournalLine.journal_entry_id == JournalEntry.id).where(
            JournalEntry.fiscal_period_id == period.id,
            JournalEntry.status == "posted",
        ).group_by(JournalEntry.id, JournalLine.currency)
    ).all()
    unbalanced = [
        {"journal_entry_id": row[0], "currency": row[1],
         "debit_minor": int(row[2]), "credit_minor": int(row[3])}
        for row in journal_totals if int(row[2]) != int(row[3])
    ]

    # A close snapshot must show cumulative balances, not only the current
    # period's movement. Use local calendar boundaries and include every posted
    # journal line for this organization up to the period end.
    calendar = db.get(FiscalCalendar, period.calendar_id)
    timezone_name = calendar.timezone_name if calendar else "UTC"
    try:
        close_zone = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise FiscalPeriodError(f"Unknown fiscal calendar timezone: {timezone_name}") from exc
    period_start_at = datetime.combine(period.start_date, datetime.min.time(), tzinfo=close_zone)
    period_end_exclusive = datetime.combine(
        period.end_date + timedelta(days=1), datetime.min.time(), tzinfo=close_zone
    )

    trial_rows = db.execute(
        select(
            LedgerAccount.code,
            LedgerAccount.title,
            JournalLine.currency,
            func.coalesce(func.sum(case(
                (JournalEntry.entry_date < period_start_at,
                 JournalLine.debit_minor - JournalLine.credit_minor),
                else_=0,
            )), 0),
            func.coalesce(func.sum(case(
                (JournalEntry.entry_date >= period_start_at, JournalLine.debit_minor),
                else_=0,
            )), 0),
            func.coalesce(func.sum(case(
                (JournalEntry.entry_date >= period_start_at, JournalLine.credit_minor),
                else_=0,
            )), 0),
            func.coalesce(func.sum(JournalLine.debit_minor - JournalLine.credit_minor), 0),
        ).join(JournalEntry, JournalEntry.id == JournalLine.journal_entry_id).join(
            LedgerAccount, LedgerAccount.id == JournalLine.account_id
        ).where(
            JournalEntry.organization_id == period.organization_id,
            JournalEntry.status == "posted",
            JournalEntry.entry_date < period_end_exclusive,
        ).group_by(
            LedgerAccount.code, LedgerAccount.title, JournalLine.currency
        ).order_by(LedgerAccount.code, JournalLine.currency)
    ).all()
    trial_balance = [
        {
            "account_code": row[0], "account_title": row[1], "currency": row[2],
            # Preserve the original keys as current-period movement for callers.
            "debit_minor": int(row[4]), "credit_minor": int(row[5]),
            "net_debit_minor": int(row[4]) - int(row[5]),
            "opening_net_minor": int(row[3]),
            "period_debit_minor": int(row[4]),
            "period_credit_minor": int(row[5]),
            "period_net_minor": int(row[4]) - int(row[5]),
            "closing_net_minor": int(row[6]),
        }
        for row in trial_rows
    ]
    # Period close must not silently accept foreign-currency exposure without
    # an explicit base currency and an approved rate effective at the cutoff.
    financial_settings = db.get(OrganizationFinancialSettings, period.organization_id)
    base_currency = financial_settings.base_currency_code if financial_settings else None
    missing_closing_exchange_rates = []
    closing_exchange_rates = []
    if base_currency:
        foreign_balances = sorted({
            row["currency"] for row in trial_balance
            if row["currency"] != base_currency and row["closing_net_minor"] != 0
        })
        for foreign_currency in foreign_balances:
            rate = db.scalar(select(ExchangeRate).where(
                ExchangeRate.organization_id == period.organization_id,
                ExchangeRate.base_currency_code == foreign_currency,
                ExchangeRate.quote_currency_code == base_currency,
                ExchangeRate.status == "approved",
                ExchangeRate.effective_at < period_end_exclusive,
            ).order_by(ExchangeRate.effective_at.desc(), ExchangeRate.id.desc()).limit(1))
            if rate is None:
                missing_closing_exchange_rates.append({
                    "currency": foreign_currency,
                    "base_currency": base_currency,
                    "as_of_date": period.end_date.isoformat(),
                })
            else:
                closing_exchange_rates.append({
                    "currency": foreign_currency,
                    "base_currency": base_currency,
                    "rate_id": rate.id,
                    "rate": format(rate.rate, "f"),
                    "effective_at": rate.effective_at.isoformat(),
                    "source_code": rate.source_code,
                    "approved_at": rate.approved_at.isoformat() if rate.approved_at else None,
                })

    currency_totals: dict[str, dict[str, int]] = {}
    for row in trial_balance:
        total = currency_totals.setdefault(row["currency"], {"debit_minor": 0, "credit_minor": 0})
        total["debit_minor"] += row["debit_minor"]
        total["credit_minor"] += row["credit_minor"]
    unbalanced_currency_totals = [
        {"currency": currency, **values}
        for currency, values in sorted(currency_totals.items())
        if values["debit_minor"] != values["credit_minor"]
    ]

    open_bank_statements = []
    for statement in db.scalars(select(BankStatement).where(
        BankStatement.organization_id == period.organization_id,
        BankStatement.status == "draft",
    )):
        if period.start_date <= _local_date(statement.statement_date, timezone_name) <= period.end_date:
            open_bank_statements.append(statement.id)

    checks = {
        "draft_journal_entries": draft_count,
        "posted_entries_without_lines": missing_lines,
        "unbalanced_journal_entries": unbalanced,
        "unbalanced_trial_balance": unbalanced_currency_totals,
        "base_currency_not_configured": base_currency is None,
        "missing_closing_exchange_rates": missing_closing_exchange_rates,
        "closing_exchange_rates": closing_exchange_rates,
        "unreconciled_bank_statements": sorted(open_bank_statements),
        "passed": (
            draft_count == 0 and not missing_lines and not unbalanced
            and not unbalanced_currency_totals and not open_bank_statements
            and base_currency is not None and not missing_closing_exchange_rates
        ),
    }
    return checks, trial_balance


def close_fiscal_period(
    fiscal_period_id: str,
    *,
    requested_by: str,
    approved_by: str,
) -> str:
    """Close a period with independent approval and an immutable hashed snapshot."""
    if not requested_by or not approved_by or requested_by == approved_by:
        raise FiscalPeriodError("Fiscal period close requires two different authorized users.")
    with session_scope() as db:
        period = db.get(FiscalPeriod, fiscal_period_id)
        if period is None:
            raise FiscalPeriodError("Fiscal period was not found.")
        organization_id = period.organization_id
    _require_period_permission(requested_by, organization_id, "fiscal_period.close.request")
    _require_period_permission(approved_by, organization_id, "fiscal_period.close.approve")

    with session_scope() as db:
        period = db.scalar(select(FiscalPeriod).where(
            FiscalPeriod.id == fiscal_period_id
        ).with_for_update())
        if period is None or period.organization_id != organization_id:
            raise FiscalPeriodError("Fiscal period was not found in this organization.")
        if period.status not in {"open", "soft_close"}:
            raise FiscalPeriodError("Only an open or soft-closed period can be closed.")
        checks, trial_balance = _period_close_snapshot(db, period)
        if not checks["passed"]:
            raise FiscalPeriodError(
                "Fiscal period close checks failed: "
                + json.dumps(checks, ensure_ascii=False, sort_keys=True)
            )
        now = datetime.now(timezone.utc)
        close_version = int(period.close_version or 0) + 1
        payload = {
            "fiscal_period_id": period.id,
            "period_code": period.period_code,
            "start_date": period.start_date.isoformat(),
            "end_date": period.end_date.isoformat(),
            "close_version": close_version,
            "checks": checks,
            "trial_balance": trial_balance,
        }
        snapshot_bytes = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        run = PeriodCloseRun(
            id=new_id(),
            organization_id=organization_id,
            fiscal_period_id=period.id,
            close_version=close_version,
            status="completed",
            checks_json=checks,
            trial_balance_json={"accounts": trial_balance},
            snapshot_sha256=hashlib.sha256(snapshot_bytes).hexdigest(),
            requested_by=requested_by,
            approved_by=approved_by,
            started_at=now,
            completed_at=now,
        )
        db.add(run)
        db.flush()
        period.status = "closed"
        period.close_version = close_version
        period.closed_at = now
        period.closed_by = approved_by
        db.add(AuditEvent(
            organization_id=organization_id,
            actor_user_id=approved_by,
            event_code="finance.fiscal_period.closed",
            entity_type="fiscal_period",
            entity_id=period.id,
            details={
                "period_code": period.period_code,
                "close_run_id": run.id,
                "close_version": close_version,
                "snapshot_sha256": run.snapshot_sha256,
                "requested_by": requested_by,
                "approved_by": approved_by,
            },
        ))
        return run.id


def request_period_reopen(
    fiscal_period_id: str,
    *,
    requested_by: str,
    reason: str,
) -> str:
    """Create an append-only reopen request; the period remains closed."""
    if not requested_by or not reason or not reason.strip():
        raise FiscalPeriodError("A reopen request requires an actor and a reason.")
    with session_scope() as db:
        period = db.get(FiscalPeriod, fiscal_period_id)
        if period is None:
            raise FiscalPeriodError("Fiscal period was not found.")
        organization_id = period.organization_id
    _require_period_permission(requested_by, organization_id, "fiscal_period.reopen.request")
    with session_scope() as db:
        period = db.scalar(select(FiscalPeriod).where(
            FiscalPeriod.id == fiscal_period_id
        ).with_for_update())
        if period is None or period.organization_id != organization_id or period.status != "closed":
            raise FiscalPeriodError("Only a closed period can be reopened.")
        close_run = db.scalar(select(PeriodCloseRun).where(
            PeriodCloseRun.fiscal_period_id == period.id,
            PeriodCloseRun.close_version == period.close_version,
            PeriodCloseRun.status == "completed",
        ))
        if close_run is None:
            raise FiscalPeriodError("The latest completed close snapshot was not found.")
        event_row = PeriodReopenEvent(
            id=new_id(),
            organization_id=organization_id,
            fiscal_period_id=period.id,
            close_run_id=close_run.id,
            request_reason=reason.strip(),
            status="pending",
            requested_by=requested_by,
            requested_at=datetime.now(timezone.utc),
        )
        db.add(event_row)
        db.flush()
        db.add(AuditEvent(
            organization_id=organization_id,
            actor_user_id=requested_by,
            event_code="finance.fiscal_period.reopen_requested",
            entity_type="fiscal_period",
            entity_id=period.id,
            details={"reopen_event_id": event_row.id, "close_run_id": close_run.id,
                     "reason": reason.strip()},
        ))
        return event_row.id


def decide_period_reopen(
    reopen_event_id: str,
    *,
    decided_by: str,
    approve: bool,
    decision_reason: str | None = None,
) -> None:
    """Approve or reject a pending reopen request with independent authorization."""
    if not decided_by:
        raise FiscalPeriodError("A decision actor is required.")
    with session_scope() as db:
        event_row = db.get(PeriodReopenEvent, reopen_event_id)
        if event_row is None:
            raise FiscalPeriodError("Period reopen request was not found.")
        organization_id = event_row.organization_id
    _require_period_permission(decided_by, organization_id, "fiscal_period.reopen.approve")

    with session_scope() as db:
        event_row = db.scalar(select(PeriodReopenEvent).where(
            PeriodReopenEvent.id == reopen_event_id
        ).with_for_update())
        if event_row is None or event_row.status != "pending":
            raise FiscalPeriodError("Only a pending reopen request can be decided.")
        if event_row.requested_by == decided_by:
            raise FiscalPeriodError("The requester cannot approve or reject their own reopen request.")
        period = db.scalar(select(FiscalPeriod).where(
            FiscalPeriod.id == event_row.fiscal_period_id
        ).with_for_update())
        if period is None or period.status != "closed":
            raise FiscalPeriodError("The fiscal period is no longer closed.")
        event_row.status = "approved" if approve else "rejected"
        event_row.decided_by = decided_by
        event_row.decided_at = datetime.now(timezone.utc)
        # Persist the approved append-only event before the period-state trigger
        # validates that event as the authorization for reopening.
        db.flush()
        if approve:
            period.status = "reopened"
        db.add(AuditEvent(
            organization_id=organization_id,
            actor_user_id=decided_by,
            event_code="finance.fiscal_period.reopen_approved" if approve else "finance.fiscal_period.reopen_rejected",
            entity_type="fiscal_period",
            entity_id=period.id,
            details={"reopen_event_id": event_row.id, "decision_reason": decision_reason or ""},
        ))
