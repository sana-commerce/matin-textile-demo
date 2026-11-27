"""Shared fiscal calendar and open-period resolution for accounting postings."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import jdatetime
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import FiscalCalendar, FiscalPeriod, Organization, new_id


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
