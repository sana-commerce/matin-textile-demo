"""Fail-closed, organization- and branch-scoped authorization engine.

RBAC grants are the maximum authority. Active policies may further restrict access
(explicit deny wins) but an allow policy never creates a grant by itself. Delegated
rights are bounded by the delegator's current effective RBAC rights.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from fnmatch import fnmatchcase
from typing import Any

from sqlalchemy import or_, select

from .access_control_models import (
    AccessAuditLog, AccessPolicy, AccessPolicyRule, DelegationPermission,
    IdentityDelegation, MembershipRoleAssignment, OrganizationMembership,
)
from .identity_core_models import Identity, IdentityUserAccountLink
from .models import Branch, Organization, Permission, Role, RolePermission, User


@dataclass(frozen=True)
class AccessDecision:
    allowed: bool
    reason: str
    identity_id: str | None = None
    membership_id: str | None = None
    policy_version: int | None = None


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _is_active_at(row: Any, now: datetime) -> bool:
    if getattr(row, "status", None) != "active":
        return False
    start = getattr(row, "valid_from", None)
    end = getattr(row, "valid_until", None)
    if start is not None and _as_utc(start) > now:
        return False
    if end is not None and _as_utc(end) <= now:
        return False
    return True


def _scope_matches(scope_type: str, assigned_branch_id: str | None,
                   requested_branch_id: str | None) -> bool:
    """A branch role never authorizes organization-wide queries."""
    if requested_branch_id is None:
        return scope_type == "organization" and assigned_branch_id is None
    return (
        (scope_type == "organization" and assigned_branch_id is None)
        or (scope_type == "branch" and assigned_branch_id == requested_branch_id)
    )


_POLICY_OPERATORS = {"$eq", "$ne", "$in", "$not_in", "$exists", "$gte", "$lte"}
_POLICY_ATTRIBUTE_KEYS = {
    "resource_owner_identity_id", "party_id", "amount_minor", "currency",
    "document_status", "is_owner", "customer_group", "risk_level",
}


def _condition_is_valid(conditions: Any, context: dict[str, Any]) -> bool:
    if conditions in (None, {}):
        return True
    if not isinstance(conditions, dict):
        return False
    for key, expected in conditions.items():
        if key not in context:
            return False
        if isinstance(expected, dict) and (
            not expected or any(op not in _POLICY_OPERATORS for op in expected)
        ):
            return False
        if isinstance(expected, dict) and any(
            op in {"$in", "$not_in"} and not isinstance(value, (list, tuple, set))
            for op, value in expected.items()
        ):
            return False
    return True


def _condition_matches(conditions: Any, context: dict[str, Any]) -> bool:
    """Evaluate a deliberately small, safe JSON predicate language."""
    if not _condition_is_valid(conditions, context):
        return False
    if conditions in (None, {}):
        return True
    for key, expected in conditions.items():
        actual = context[key]
        if isinstance(expected, dict):
            for op, value in expected.items():
                try:
                    if op == "$eq" and actual != value:
                        return False
                    if op == "$ne" and actual == value:
                        return False
                    if op == "$in" and actual not in value:
                        return False
                    if op == "$not_in" and actual in value:
                        return False
                    if op == "$exists" and ((actual is not None) != bool(value)):
                        return False
                    if op == "$gte" and (actual is None or actual < value):
                        return False
                    if op == "$lte" and (actual is None or actual > value):
                        return False
                except (TypeError, ValueError):
                    return False
        elif actual != expected:
            return False
    return True


def _base_grant(db, *, identity_id: str, organization_id: str,
                permission_id: str, branch_id: str | None, now: datetime):
    stmt = (
        select(OrganizationMembership, MembershipRoleAssignment)
        .join(MembershipRoleAssignment,
              MembershipRoleAssignment.membership_id == OrganizationMembership.id)
        .join(Role, Role.id == MembershipRoleAssignment.role_id)
        .join(RolePermission, RolePermission.role_id == Role.id)
        .where(
            OrganizationMembership.identity_id == identity_id,
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.status == "active",
            MembershipRoleAssignment.status == "active",
            RolePermission.permission_id == permission_id,
        )
    )
    for membership, assignment in db.execute(stmt):
        if _is_active_at(assignment, now) and _scope_matches(
            assignment.scope_type, assignment.branch_id, branch_id
        ):
            return membership.id
    return None


def _delegated_grant(db, *, identity_id: str, organization_id: str,
                     permission_id: str, branch_id: str | None, now: datetime):
    """Return delegate membership only if delegator currently owns the same right."""
    stmt = (
        select(IdentityDelegation, OrganizationMembership)
        .join(OrganizationMembership,
              OrganizationMembership.id == IdentityDelegation.membership_id)
        .join(DelegationPermission,
              DelegationPermission.delegation_id == IdentityDelegation.id)
        .where(
            IdentityDelegation.organization_id == organization_id,
            IdentityDelegation.delegate_identity_id == identity_id,
            IdentityDelegation.status == "active",
            IdentityDelegation.approved_at.is_not(None),
            IdentityDelegation.valid_from <= now,
            IdentityDelegation.valid_until > now,
            OrganizationMembership.identity_id == identity_id,
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.status == "active",
            DelegationPermission.permission_id == permission_id,
        )
    )
    for delegation, delegate_membership in db.execute(stmt):
        if not _is_active_at(delegate_membership, now):
            continue
        if not _scope_matches(delegation.scope_type, delegation.branch_id, branch_id):
            continue
        delegator = db.get(Identity, delegation.delegator_identity_id)
        if not delegator or delegator.status != "active":
            continue
        delegator_membership = db.scalar(select(OrganizationMembership.id).where(
            OrganizationMembership.identity_id == delegation.delegator_identity_id,
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.status == "active",
        ).limit(1))
        if not delegator_membership:
            continue
        if _base_grant(
            db, identity_id=delegation.delegator_identity_id,
            organization_id=organization_id, permission_id=permission_id,
            branch_id=branch_id, now=now,
        ):
            return delegate_membership.id
    return None


def _policy_denial(db, *, organization_id: str, permission_id: str,
                   resource_type: str, action: str, context: dict[str, Any]):
    policies = db.execute(
        select(AccessPolicy, AccessPolicyRule)
        .join(AccessPolicyRule, AccessPolicyRule.policy_id == AccessPolicy.id)
        .where(
            AccessPolicy.status == "active",
            or_(AccessPolicy.organization_id == organization_id,
                AccessPolicy.organization_id.is_(None)),
            or_(AccessPolicyRule.permission_id == permission_id,
                AccessPolicyRule.permission_id.is_(None)),
        )
        .order_by(AccessPolicy.priority, AccessPolicyRule.priority)
    ).all()
    for policy, rule in policies:
        if not fnmatchcase(resource_type, rule.resource_pattern):
            continue
        if not fnmatchcase(action, rule.action_pattern):
            continue
        if rule.effect == "deny":
            # Malformed deny conditions fail closed instead of silently allowing.
            if not _condition_is_valid(rule.condition_json, context):
                return policy.version
            if _condition_matches(rule.condition_json, context):
                return policy.version
    return None


def _audit(db, *, organization_id: str | None, identity_id: str | None,
           membership_id: str | None, permission_code: str,
           resource_type: str | None, resource_id: str | None,
           decision: str, reason: str, policy_version: int | None,
           correlation_id: str | None, ip_address: str | None,
           now: datetime) -> None:
    db.add(AccessAuditLog(
        organization_id=organization_id, identity_id=identity_id,
        membership_id=membership_id, permission_code=permission_code,
        resource_type=resource_type, resource_id=resource_id,
        decision=decision, decision_reason=reason[:180],
        policy_version=policy_version, correlation_id=correlation_id,
        ip_address=ip_address, occurred_at=now,
    ))


def evaluate_access(db, *, identity_id: str, organization_id: str,
                    permission_code: str, branch_id: str | None = None,
                    resource_type: str | None = None,
                    resource_id: str | None = None,
                    action: str | None = None,
                    attributes: dict[str, Any] | None = None,
                    correlation_id: str | None = None,
                    ip_address: str | None = None,
                    now: datetime | None = None,
                    audit: bool = True) -> AccessDecision:
    """Evaluate one authorization request inside the caller's DB transaction."""
    now = _as_utc(now or _now_utc())
    permission = db.scalar(select(Permission).where(Permission.code == permission_code))
    resource_type = resource_type or permission_code.split(".", 1)[0]
    action = action or (permission_code.split(".", 1)[1]
                        if "." in permission_code else permission_code)
    membership_id = None
    policy_version = None
    reason = "permission_not_registered"

    identity = db.get(Identity, identity_id)
    organization = db.get(Organization, organization_id)
    if not identity or identity.status != "active":
        reason = "identity_inactive"
    elif not organization or not organization.is_active:
        reason = "organization_inactive"
    elif branch_id is not None and not db.scalar(select(Branch.id).where(
        Branch.id == branch_id, Branch.organization_id == organization_id,
        Branch.is_active.is_(True),
    )):
        reason = "branch_scope_invalid"
    elif not permission:
        reason = "permission_not_registered"
    else:
        active_membership = db.scalar(select(OrganizationMembership.id).where(
            OrganizationMembership.identity_id == identity_id,
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.status == "active",
        ).limit(1))
        if not active_membership:
            reason = "membership_missing"
        else:
            membership_id = _base_grant(
                db, identity_id=identity_id, organization_id=organization_id,
                permission_id=permission.id, branch_id=branch_id, now=now,
            )
            if membership_id:
                reason = "rbac_grant"
            else:
                membership_id = _delegated_grant(
                    db, identity_id=identity_id, organization_id=organization_id,
                    permission_id=permission.id, branch_id=branch_id, now=now,
                )
                reason = "delegated_grant" if membership_id else "no_role_grant"

            if membership_id:
                policy_context = {
                    "identity_id": identity_id,
                    "organization_id": organization_id,
                    "branch_id": branch_id,
                    "resource_type": resource_type,
                    "resource_id": resource_id,
                }
                if attributes:
                    # Only server-derived facts may extend context; scope keys cannot be replaced.
                    if any(key not in _POLICY_ATTRIBUTE_KEYS for key in attributes):
                        reason = "policy_context_invalid"
                    else:
                        policy_context.update(attributes)
                if membership_id:
                    policy_version = _policy_denial(
                    db, organization_id=organization_id,
                    permission_id=permission.id, resource_type=resource_type,
                    action=action, context=policy_context,
                )
                if policy_version is not None:
                    reason = "policy_explicit_deny"

    allowed = reason in {"rbac_grant", "delegated_grant"}
    if audit:
        _audit(
            db, organization_id=organization_id, identity_id=identity_id,
            membership_id=membership_id, permission_code=permission_code,
            resource_type=resource_type, resource_id=resource_id,
            decision="allow" if allowed else "deny", reason=reason,
            policy_version=policy_version, correlation_id=correlation_id,
            ip_address=ip_address, now=now,
        )
    return AccessDecision(allowed, reason, identity_id, membership_id, policy_version)


def evaluate_user_permission(user_id: str, organization_id: str,
                             permission_code: str, branch_id: str | None = None,
                             **kwargs) -> AccessDecision | None:
    """Use canonical Identity for linked accounts; None means legacy-only account."""
    from .db import session_scope

    with session_scope() as db:
        link = db.scalar(select(IdentityUserAccountLink).join(
            Identity, Identity.id == IdentityUserAccountLink.identity_id
        ).join(User, User.id == IdentityUserAccountLink.user_id).where(
            IdentityUserAccountLink.user_id == user_id,
            User.is_active.is_(True),
        ))
        if not link:
            return None
        if link.link_status != "active":
            decision = AccessDecision(False, "identity_account_link_inactive", link.identity_id)
            _audit(
                db, organization_id=organization_id, identity_id=link.identity_id,
                membership_id=None, permission_code=permission_code,
                resource_type=kwargs.get("resource_type"), resource_id=kwargs.get("resource_id"),
                decision="deny", reason=decision.reason, policy_version=None,
                correlation_id=kwargs.get("correlation_id"), ip_address=kwargs.get("ip_address"),
                now=_now_utc(),
            )
            return decision
        return evaluate_access(
            db, identity_id=link.identity_id, organization_id=organization_id,
            permission_code=permission_code, branch_id=branch_id, **kwargs,
        )
