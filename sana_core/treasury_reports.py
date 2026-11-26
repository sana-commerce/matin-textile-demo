"""Read-only treasury reporting queries and balance summaries."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from sqlalchemy import func, select

from .db import session_scope
from .models import (TreasuryCheck, TreasuryCheckAllocation, TreasuryCheckAllocationReversal, TreasuryCheckEvent)


def summarize_check_balances(items: list[dict], *, as_of: datetime | None = None) -> dict:
    """Summarize check exposure without conflating physical and allocation states."""
    moment = as_of or datetime.now(timezone.utc)
    today = moment.date()
    totals: dict[str, dict[str, int]] = {}
    status_counts: dict[str, int] = {}
    due_soon = overdue = 0
    for item in items:
        currency = item["currency"]
        bucket = totals.setdefault(currency, {
            "face_value_minor": 0, "allocated_minor": 0, "unallocated_minor": 0,
            "remaining_minor": 0, "check_count": 0,
        })
        face = int(item["amount_minor"])
        allocated = int(item["allocated_minor"])
        remaining = face - allocated
        bucket["face_value_minor"] += face
        bucket["allocated_minor"] += allocated
        bucket["unallocated_minor"] += max(face - allocated, 0)
        bucket["remaining_minor"] += remaining
        bucket["check_count"] += 1
        status_counts[item["status"]] = status_counts.get(item["status"], 0) + 1
        due = item["due_date"].date() if isinstance(item["due_date"], datetime) else item["due_date"]
        if item["status"] in {"in_custody", "deposited", "bounced"} and remaining > 0:
            if due < today:
                overdue += 1
            elif due <= (today + timedelta(days=7)):
                due_soon += 1
    return {
        "by_currency": totals,
        "physical_status_counts": status_counts,
        "overdue_check_count": overdue,
        "due_within_7_days_count": due_soon,
        "check_count": len(items),
    }


def list_check_balances(organization_id: str) -> list[dict]:
    """Return organization-scoped checks with their allocated and remaining balances."""
    allocated = (
        select(
            TreasuryCheckAllocation.check_id.label("check_id"),
            func.coalesce(func.sum(TreasuryCheckAllocation.amount_minor), 0).label("allocated_minor"),
        )
        .group_by(TreasuryCheckAllocation.check_id)
        .subquery()
    )
    reversed_amounts = (
        select(
            TreasuryCheckAllocation.check_id.label("check_id"),
            func.coalesce(func.sum(TreasuryCheckAllocationReversal.amount_minor), 0).label("reversed_minor"),
        )
        .join(TreasuryCheckAllocation,
              TreasuryCheckAllocation.id == TreasuryCheckAllocationReversal.allocation_id)
        .group_by(TreasuryCheckAllocation.check_id)
        .subquery()
    )
    net_allocated = (
        func.coalesce(allocated.c.allocated_minor, 0)
        - func.coalesce(reversed_amounts.c.reversed_minor, 0)
    )
    with session_scope() as db:
        rows = db.execute(
            select(TreasuryCheck, net_allocated)
            .outerjoin(allocated, allocated.c.check_id == TreasuryCheck.id)
            .outerjoin(reversed_amounts, reversed_amounts.c.check_id == TreasuryCheck.id)
            .where(TreasuryCheck.organization_id == organization_id)
            .order_by(TreasuryCheck.due_date, TreasuryCheck.created_at)
        ).all()
        return [{
            "id": check.id,
            "direction": check.direction,
            "check_number": check.check_number,
            "amount_minor": int(check.amount_minor),
            "allocated_minor": int(allocated_minor),
            "remaining_minor": int(check.amount_minor) - int(allocated_minor),
            "currency": check.currency,
            "status": check.status,
            "allocation_status": check.allocation_status,
            "current_custodian": check.current_custodian,
            "due_date": check.due_date,
            "received_at": check.received_at,
            "issued_at": check.issued_at,
            "received_from_person_id": check.received_from_person_id,
            "issued_to_person_id": check.issued_to_person_id,
        } for check, allocated_minor in rows]


def get_check_history(check_id: str) -> list[dict]:
    """Return chronological immutable event history for one check."""
    with session_scope() as db:
        events = db.scalars(
            select(TreasuryCheckEvent)
            .where(TreasuryCheckEvent.check_id == check_id)
            .order_by(TreasuryCheckEvent.occurred_at, TreasuryCheckEvent.id)
        ).all()
        return [{
            "event_code": event.event_code,
            "from_status": event.from_status,
            "to_status": event.to_status,
            "from_allocation_status": event.from_allocation_status,
            "to_allocation_status": event.to_allocation_status,
            "from_custodian": event.from_custodian,
            "to_custodian": event.to_custodian,
            "amount_minor": event.amount_minor,
            "occurred_at": event.occurred_at,
            "actor_user_id": event.actor_user_id,
            "memo": event.memo,
        } for event in events]


def get_treasury_dashboard(organization_id: str, *, as_of: datetime | None = None) -> dict:
    """Compose a dashboard summary and the detailed check balance rows."""
    checks = list_check_balances(organization_id)
    return {
        "summary": summarize_check_balances(checks, as_of=as_of),
        "checks": checks,
    }
