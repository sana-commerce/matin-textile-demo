"""Central append-only activity event writer and organization-scoped query service."""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import desc, select

from .db import session_scope
from .models import AuditEvent


class EventError(ValueError):
    """Invalid event payload or search criteria."""


ACTOR_TYPES = frozenset({
    "owner", "manager", "employee", "customer", "supplier",
    "sales_rep", "system", "ai_agent", "api", "integration",
})
SEVERITIES = frozenset({"debug", "info", "warning", "error", "critical"})
OUTCOMES = frozenset({"success", "failure", "denied", "partial"})
SOURCES = frozenset({
    "web", "mobile", "api", "background", "system", "ai",
    "integration", "import", "scheduled",
})
_SENSITIVE_KEY = re.compile(
    r"(password|passwd|token|secret|authorization|cookie|csrf|"
    r"national.?id|card.?number|cvv|private.?key|access.?key)",
    re.IGNORECASE,
)


def _clean(value: Any, *, depth: int = 0) -> Any:
    """Bound and redact event details; never persist credentials or payment secrets."""
    if depth > 5:
        return "[depth-limited]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value[:2000]
    if isinstance(value, dict):
        result = {}
        for key, item in list(value.items())[:100]:
            safe_key = str(key)[:100]
            result[safe_key] = "[REDACTED]" if _SENSITIVE_KEY.search(safe_key) else _clean(
                item, depth=depth + 1
            )
        return result
    if isinstance(value, (list, tuple, set)):
        return [_clean(item, depth=depth + 1) for item in list(value)[:100]]
    return str(value)[:500]


def record_event(
    *,
    event_code: str,
    organization_id: str | None = None,
    branch_id: str | None = None,
    actor_user_id: str | None = None,
    actor_type: str = "system",
    actor_label: str | None = None,
    category: str = "general",
    severity: str = "info",
    outcome: str = "success",
    source: str = "application",
    entity_type: str | None = None,
    entity_id: str | None = None,
    correlation_id: str | None = None,
    request_id: str | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
    duration_ms: int | None = None,
    details: dict | None = None,
    occurred_at: datetime | None = None,
) -> str:
    """Append one event. Call only after the business transaction outcome is known.

    Events are never updated by this service. Sensitive keys in details are redacted.
    """
    if not isinstance(event_code, str) or not event_code.strip() or len(event_code) > 120:
        raise EventError("event_code is required and must be at most 120 characters.")
    if actor_type not in ACTOR_TYPES:
        raise EventError(f"Unsupported actor_type: {actor_type}")
    if severity not in SEVERITIES or outcome not in OUTCOMES:
        raise EventError("Invalid event severity or outcome.")
    if not isinstance(source, str) or not source.strip() or len(source) > 40:
        raise EventError("A valid event source is required.")
    if not isinstance(category, str) or not category.strip() or len(category) > 60:
        raise EventError("A valid event category is required.")
    if details is not None and not isinstance(details, dict):
        raise EventError("Event details must be a dictionary.")
    if duration_ms is not None and (not isinstance(duration_ms, int) or duration_ms < 0):
        raise EventError("duration_ms must be a non-negative integer.")
    event_id = str(uuid.uuid4())
    timestamp = occurred_at or datetime.now(timezone.utc)
    if timestamp.tzinfo is None:
        raise EventError("occurred_at must include a timezone.")
    event = AuditEvent(
        id=event_id,
        organization_id=organization_id,
        branch_id=branch_id,
        actor_user_id=actor_user_id,
        actor_type=actor_type,
        actor_label=(actor_label or "")[:180] or None,
        event_code=event_code.strip(),
        category=category.strip(),
        severity=severity,
        outcome=outcome,
        source=source,
        entity_type=(entity_type or "")[:100] or None,
        entity_id=(entity_id or "")[:100] or None,
        correlation_id=(correlation_id or "")[:80] or None,
        request_id=(request_id or "")[:80] or None,
        ip_address=(ip_address or "")[:64] or None,
        user_agent=(user_agent or "")[:500] or None,
        duration_ms=duration_ms,
        details=_clean(details or {}),
        occurred_at=timestamp,
    )
    with session_scope() as db:
        db.add(event)
        db.flush()
    return event_id


def search_events(
    *,
    organization_id: str,
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    event_code: str | None = None,
    category: str | None = None,
    actor_type: str | None = None,
    actor_user_id: str | None = None,
    outcome: str | None = None,
    severity: str | None = None,
    source: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    branch_id: str | None = None,
    correlation_id: str | None = None,
    keyword: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict:
    """Search only within one organization; newest events first with stable paging."""
    if not organization_id:
        raise EventError("organization_id is required.")
    if start_at and end_at and start_at > end_at:
        raise EventError("start_at must be earlier than end_at.")
    if page < 1 or page_size < 1 or page_size > 200:
        raise EventError("page must be positive and page_size must be between 1 and 200.")
    if actor_type and actor_type not in ACTOR_TYPES:
        raise EventError("Unsupported actor_type.")
    if outcome and outcome not in OUTCOMES:
        raise EventError("Unsupported outcome.")
    if severity and severity not in SEVERITIES:
        raise EventError("Unsupported severity.")

    stmt = select(AuditEvent).where(AuditEvent.organization_id == organization_id)
    if start_at:
        stmt = stmt.where(AuditEvent.occurred_at >= start_at)
    if end_at:
        stmt = stmt.where(AuditEvent.occurred_at <= end_at)
    for column, value in (
        (AuditEvent.event_code, event_code),
        (AuditEvent.category, category),
        (AuditEvent.actor_type, actor_type),
        (AuditEvent.actor_user_id, actor_user_id),
        (AuditEvent.outcome, outcome),
        (AuditEvent.severity, severity),
        (AuditEvent.source, source),
        (AuditEvent.entity_type, entity_type),
        (AuditEvent.entity_id, entity_id),
        (AuditEvent.branch_id, branch_id),
        (AuditEvent.correlation_id, correlation_id),
    ):
        if value:
            stmt = stmt.where(column == value)
    if keyword:
        # Deliberately search indexed/low-risk identifiers only, not arbitrary JSON
        # that could contain personal or confidential business details.
        term = f"%{keyword.strip()[:100]}%"
        stmt = stmt.where(
            AuditEvent.event_code.ilike(term)
            | AuditEvent.category.ilike(term)
            | AuditEvent.entity_type.ilike(term)
            | AuditEvent.entity_id.ilike(term)
            | AuditEvent.actor_label.ilike(term)
        )

    with session_scope() as db:
        from sqlalchemy import func
        total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = db.scalars(
            stmt.order_by(desc(AuditEvent.occurred_at), desc(AuditEvent.id))
            .offset((page - 1) * page_size).limit(page_size)
        ).all()
        items = [{
            "id": row.id,
            "occurred_at": row.occurred_at.isoformat(),
            "organization_id": row.organization_id,
            "branch_id": row.branch_id,
            "actor_user_id": row.actor_user_id,
            "actor_type": row.actor_type,
            "actor_label": row.actor_label,
            "event_code": row.event_code,
            "category": row.category,
            "severity": row.severity,
            "outcome": row.outcome,
            "source": row.source,
            "entity_type": row.entity_type,
            "entity_id": row.entity_id,
            "correlation_id": row.correlation_id,
            "request_id": row.request_id,
            "ip_address": row.ip_address,
            "duration_ms": row.duration_ms,
            "details": row.details,
        } for row in rows]
    return {
        "organization_id": organization_id,
        "page": page,
        "page_size": page_size,
        "total": total,
        "pages": (total + page_size - 1) // page_size,
        "items": items,
    }
