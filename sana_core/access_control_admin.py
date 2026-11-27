"""Safe administrative operations for scoped SANA roles and delegations."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select

from .access_control import _scope_matches
from .access_control_models import (
    AccessAuditLog, DelegationPermission, IdentityDelegation,
    MembershipRoleAssignment, OrganizationMembership,
)
from .identity_core_models import Identity
from .models import Branch, Organization, Permission, Role, RolePermission


class AccessControlError(ValueError):
    """Raised when an access-control change would violate a security invariant."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _direct_permission_codes(db, identity_id: str, organization_id: str,
                             branch_id: str | None, now: datetime | None = None) -> set[str]:
    now = now or _now()
    rows = db.execute(
        select(Permission.code, MembershipRoleAssignment)
        .join(RolePermission, RolePermission.permission_id == Permission.id)
        .join(Role, Role.id == RolePermission.role_id)
        .join(MembershipRoleAssignment, MembershipRoleAssignment.role_id == Role.id)
        .join(OrganizationMembership,
              OrganizationMembership.id == MembershipRoleAssignment.membership_id)
        .where(
            OrganizationMembership.identity_id == identity_id,
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.status == "active",
            MembershipRoleAssignment.status == "active",
        )
    ).all()
    from .access_control import _is_active_at
    return {
        code for code, assignment in rows
        if _is_active_at(assignment, now)
        and _scope_matches(assignment.scope_type, assignment.branch_id, branch_id)
    }


def _require_active_identity_membership(db, identity_id: str, organization_id: str):
    identity = db.get(Identity, identity_id)
    if not identity or identity.status != "active":
        raise AccessControlError("هویت درخواست‌کننده فعال نیست.")
    membership = db.scalar(select(OrganizationMembership).where(
        OrganizationMembership.identity_id == identity_id,
        OrganizationMembership.organization_id == organization_id,
        OrganizationMembership.status == "active",
    ).limit(1))
    if not membership:
        raise AccessControlError("عضویت فعال در این سازمان وجود ندارد.")
    return membership


def _validate_scope(db, organization_id: str, scope_type: str,
                    branch_id: str | None):
    if scope_type not in {"organization", "branch"}:
        raise AccessControlError("نوع محدوده دسترسی معتبر نیست.")
    if scope_type == "organization" and branch_id is not None:
        raise AccessControlError("نقش سازمانی نباید شناسه شعبه داشته باشد.")
    if scope_type == "branch":
        if not branch_id:
            raise AccessControlError("برای محدوده شعبه، انتخاب شعبه الزامی است.")
        branch = db.get(Branch, branch_id)
        if not branch or branch.organization_id != organization_id or not branch.is_active:
            raise AccessControlError("شعبه انتخاب‌شده فعال نیست یا متعلق به این سازمان نیست.")


def assign_role(db, *, actor_identity_id: str, membership_id: str,
                role_id: str, scope_type: str = "organization",
                branch_id: str | None = None,
                valid_from: datetime | None = None,
                valid_until: datetime | None = None) -> MembershipRoleAssignment:
    """Assign only permissions the actor can currently exercise in this scope."""
    target = db.get(OrganizationMembership, membership_id)
    role = db.get(Role, role_id)
    if not target or target.status not in {"active", "invited"}:
        raise AccessControlError("عضویت مقصد معتبر یا قابل استفاده نیست.")
    organization = db.get(Organization, target.organization_id)
    if not organization or not organization.is_active:
        raise AccessControlError("سازمان مقصد فعال نیست.")
    target_identity = db.get(Identity, target.identity_id)
    if not target_identity or target_identity.status != "active":
        raise AccessControlError("هویت عضو مقصد فعال نیست.")
    if not role:
        raise AccessControlError("نقش انتخاب‌شده وجود ندارد.")
    _validate_scope(db, target.organization_id, scope_type, branch_id)
    _require_active_identity_membership(db, actor_identity_id, target.organization_id)
    actor_permissions = _direct_permission_codes(
        db, actor_identity_id, target.organization_id, branch_id
    )
    if "access.roles.assign" not in actor_permissions:
        raise AccessControlError("مجوز واگذاری نقش ندارید.")
    if role.is_system and "access.roles.assign_system" not in actor_permissions:
        raise AccessControlError("واگذاری نقش سیستمی نیازمند مجوز ویژه است.")
    required = set(db.execute(
        select(Permission.code).join(
            RolePermission, RolePermission.permission_id == Permission.id
        ).where(RolePermission.role_id == role_id)
    ).scalars().all())
    if not required.issubset(actor_permissions):
        raise AccessControlError("نمی‌توانید نقشی با اختیارات بیشتر از اختیارات فعلی خود واگذار کنید.")
    if valid_from and valid_until and valid_until < valid_from:
        raise AccessControlError("پایان اعتبار نقش نمی‌تواند پیش از شروع آن باشد.")
    duplicate = db.scalar(select(MembershipRoleAssignment.id).where(
        MembershipRoleAssignment.membership_id == membership_id,
        MembershipRoleAssignment.role_id == role_id,
        MembershipRoleAssignment.scope_type == scope_type,
        MembershipRoleAssignment.branch_id == branch_id,
        MembershipRoleAssignment.status == "active",
    ).limit(1))
    if duplicate:
        raise AccessControlError("این نقش در همین محدوده قبلاً به عضو واگذار شده است.")
    assignment = MembershipRoleAssignment(
        membership_id=membership_id, role_id=role_id,
        scope_type=scope_type, branch_id=branch_id,
        status="active", valid_from=valid_from, valid_until=valid_until,
        assigned_by_identity_id=actor_identity_id,
    )
    db.add(assignment)
    db.flush()
    db.add(AccessAuditLog(
        organization_id=target.organization_id, identity_id=actor_identity_id,
        membership_id=membership_id, permission_code="access.roles.assign",
        resource_type="membership_role_assignment", resource_id=assignment.id,
        decision="allow", decision_reason="role_assigned_within_actor_authority",
        occurred_at=_now(),
    ))
    return assignment


def create_delegation(db, *, delegator_identity_id: str,
                      delegate_membership_id: str, permission_codes: list[str],
                      scope_type: str = "organization",
                      branch_id: str | None = None,
                      valid_from: datetime, valid_until: datetime,
                      reason: str | None = None) -> IdentityDelegation:
    """Create a pending delegation limited to explicit scope and direct rights."""
    delegate_membership = db.get(OrganizationMembership, delegate_membership_id)
    if not delegate_membership or delegate_membership.status != "active":
        raise AccessControlError("عضویت فعال دریافت‌کننده تفویض یافت نشد.")
    if delegate_membership.identity_id == delegator_identity_id:
        raise AccessControlError("تفویض اختیار به خود مجاز نیست.")
    organization_id = delegate_membership.organization_id
    _require_active_identity_membership(db, delegator_identity_id, organization_id)
    _require_active_identity_membership(db, delegate_membership.identity_id, organization_id)
    _validate_scope(db, organization_id, scope_type, branch_id)
    now = _now()
    if valid_until <= max(valid_from, now):
        raise AccessControlError("بازه اعتبار تفویض باید در آینده یا در حال اجرا و دارای پایان معتبر باشد.")
    codes = sorted(set(permission_codes or []))
    if not codes:
        raise AccessControlError("حداقل یک مجوز برای تفویض باید انتخاب شود.")
    granted = _direct_permission_codes(
        db, delegator_identity_id, organization_id,
        branch_id if scope_type == "branch" else None, now,
    )
    if "access.delegations.create" not in granted:
        raise AccessControlError("مجوز ایجاد تفویض اختیار را ندارید.")
    if not set(codes).issubset(granted):
        raise AccessControlError("تفویض شامل مجوزی خارج از اختیارات مستقیم شماست.")
    permissions = db.execute(select(Permission.id, Permission.code).where(
        Permission.code.in_(codes)
    )).all()
    if {code for _, code in permissions} != set(codes):
        raise AccessControlError("یکی از مجوزهای درخواستی در سامانه تعریف نشده است.")
    delegation = IdentityDelegation(
        organization_id=organization_id,
        membership_id=delegate_membership_id,
        delegator_identity_id=delegator_identity_id,
        delegate_identity_id=delegate_membership.identity_id,
        scope_type=scope_type, branch_id=branch_id,
        status="pending", reason=(reason or "")[:1000] or None,
        valid_from=valid_from, valid_until=valid_until,
    )
    db.add(delegation)
    db.flush()
    for permission_id, _ in permissions:
        db.add(DelegationPermission(
            delegation_id=delegation.id, permission_id=permission_id
        ))
    db.add(AccessAuditLog(
        organization_id=organization_id, identity_id=delegator_identity_id,
        membership_id=delegate_membership_id, permission_code="access.delegations.create",
        resource_type="identity_delegation", resource_id=delegation.id,
        decision="allow", decision_reason="delegation_created_pending_approval",
        occurred_at=now,
    ))
    return delegation


def approve_delegation(db, *, delegation_id: str,
                       approver_identity_id: str) -> IdentityDelegation:
    delegation = db.get(IdentityDelegation, delegation_id)
    if not delegation or delegation.status != "pending":
        raise AccessControlError("تفویض در وضعیت انتظار تأیید نیست.")
    if approver_identity_id in {
        delegation.delegator_identity_id, delegation.delegate_identity_id
    }:
        raise AccessControlError("تأیید تفویض توسط طرفین آن مجاز نیست.")
    _require_active_identity_membership(db, approver_identity_id, delegation.organization_id)
    _require_active_identity_membership(db, delegation.delegator_identity_id, delegation.organization_id)
    scope_branch = delegation.branch_id if delegation.scope_type == "branch" else None
    approver_permissions = _direct_permission_codes(
        db, approver_identity_id, delegation.organization_id, scope_branch
    )
    if "access.delegations.approve" not in approver_permissions:
        raise AccessControlError("مجوز تأیید تفویض اختیار را ندارید.")
    delegate_membership = db.get(OrganizationMembership, delegation.membership_id)
    if not delegate_membership or delegate_membership.status != "active":
        raise AccessControlError("عضویت دریافت‌کننده تفویض دیگر فعال نیست.")
    rows = db.execute(
        select(Permission.code)
        .join(DelegationPermission, DelegationPermission.permission_id == Permission.id)
        .where(DelegationPermission.delegation_id == delegation.id)
    ).scalars().all()
    delegator_permissions = _direct_permission_codes(
        db, delegation.delegator_identity_id, delegation.organization_id, scope_branch
    )
    if not set(rows).issubset(delegator_permissions):
        raise AccessControlError("اختیارات تفویض‌کننده تغییر کرده است؛ این تفویض دیگر معتبر نیست.")
    now = _now()
    if delegation.valid_until <= now:
        raise AccessControlError("مهلت تفویض به پایان رسیده است.")
    delegation.status = "active"
    delegation.approved_by_identity_id = approver_identity_id
    delegation.approved_at = now
    db.add(AccessAuditLog(
        organization_id=delegation.organization_id, identity_id=approver_identity_id,
        membership_id=delegation.membership_id, permission_code="access.delegations.approve",
        resource_type="identity_delegation", resource_id=delegation.id,
        decision="allow", decision_reason="delegation_approved",
        occurred_at=now,
    ))
    db.flush()
    return delegation


def revoke_delegation(db, *, delegation_id: str,
                      actor_identity_id: str) -> IdentityDelegation:
    delegation = db.get(IdentityDelegation, delegation_id)
    if not delegation or delegation.status not in {"pending", "active"}:
        raise AccessControlError("تفویض قابل لغو نیست.")
    if actor_identity_id != delegation.delegator_identity_id:
        _require_active_identity_membership(db, actor_identity_id, delegation.organization_id)
        scope_branch = delegation.branch_id if delegation.scope_type == "branch" else None
        actor_permissions = _direct_permission_codes(
            db, actor_identity_id, delegation.organization_id, scope_branch
        )
        if "access.delegations.manage" not in actor_permissions:
            raise AccessControlError("فقط تفویض‌کننده یا مدیر دارای مجوز می‌تواند تفویض را لغو کند.")
    now = _now()
    delegation.status = "revoked"
    delegation.revoked_at = now
    db.add(AccessAuditLog(
        organization_id=delegation.organization_id, identity_id=actor_identity_id,
        membership_id=delegation.membership_id, permission_code="access.delegations.manage",
        resource_type="identity_delegation", resource_id=delegation.id,
        decision="allow", decision_reason="delegation_revoked",
        occurred_at=now,
    ))
    db.flush()
    return delegation
