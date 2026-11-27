"""Organization membership, scoped RBAC, policy and delegation models."""
from __future__ import annotations

from datetime import datetime
from sqlalchemy import (
    Boolean, CheckConstraint, DateTime, ForeignKey, Index, JSON, String,
    Text, UniqueConstraint, func
)
from sqlalchemy.orm import Mapped, mapped_column

from .models import Base, TimestampMixin, new_id, utcnow


class OrganizationMembership(Base, TimestampMixin):
    __tablename__ = "organization_memberships"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    identity_id: Mapped[str] = mapped_column(ForeignKey("identities.id", ondelete="RESTRICT"), nullable=False)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="invited")
    membership_code: Mapped[str | None] = mapped_column(String(80))
    joined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint("identity_id", "organization_id", name="uq_org_membership_identity_org"),
        CheckConstraint("status IN ('invited','active','suspended','left','revoked')", name="ck_org_membership_status"),
        Index("ix_org_membership_org_status", "organization_id", "status"),
    )


class MembershipRoleAssignment(Base, TimestampMixin):
    __tablename__ = "membership_role_assignments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    membership_id: Mapped[str] = mapped_column(ForeignKey("organization_memberships.id", ondelete="CASCADE"), nullable=False)
    role_id: Mapped[str] = mapped_column(ForeignKey("roles.id", ondelete="RESTRICT"), nullable=False)
    scope_type: Mapped[str] = mapped_column(String(20), nullable=False, default="organization")
    branch_id: Mapped[str | None] = mapped_column(ForeignKey("branches.id", ondelete="RESTRICT"), index=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    assigned_by_identity_id: Mapped[str | None] = mapped_column(ForeignKey("identities.id", ondelete="SET NULL"))
    __table_args__ = (
        CheckConstraint("scope_type IN ('organization','branch')", name="ck_membership_role_scope"),
        CheckConstraint("(scope_type = 'organization' AND branch_id IS NULL) OR (scope_type = 'branch' AND branch_id IS NOT NULL)", name="ck_membership_role_branch_scope"),
        CheckConstraint("status IN ('active','suspended','revoked','expired')", name="ck_membership_role_status"),
        CheckConstraint("valid_until IS NULL OR valid_from IS NULL OR valid_until >= valid_from", name="ck_membership_role_validity"),
        Index("ix_membership_role_active", "membership_id", "status", "scope_type"),
    )


class AccessPolicy(Base, TimestampMixin):
    __tablename__ = "access_policies"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str | None] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    policy_code: Mapped[str] = mapped_column(String(100), nullable=False)
    title: Mapped[str] = mapped_column(String(180), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")
    version: Mapped[int] = mapped_column(nullable=False, default=1)
    priority: Mapped[int] = mapped_column(nullable=False, default=100)
    __table_args__ = (
        UniqueConstraint("organization_id", "policy_code", name="uq_access_policy_org_code"),
        CheckConstraint("status IN ('draft','active','disabled','archived')", name="ck_access_policy_status"),
        CheckConstraint("version > 0", name="ck_access_policy_version"),
        Index("ix_access_policy_org_status_priority", "organization_id", "status", "priority"),
    )


class AccessPolicyRule(Base, TimestampMixin):
    __tablename__ = "access_policy_rules"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    policy_id: Mapped[str] = mapped_column(ForeignKey("access_policies.id", ondelete="CASCADE"), nullable=False)
    permission_id: Mapped[str | None] = mapped_column(ForeignKey("permissions.id", ondelete="CASCADE"))
    resource_pattern: Mapped[str] = mapped_column(String(180), nullable=False, default="*")
    action_pattern: Mapped[str] = mapped_column(String(80), nullable=False, default="*")
    effect: Mapped[str] = mapped_column(String(10), nullable=False)
    condition_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    priority: Mapped[int] = mapped_column(nullable=False, default=100)
    is_terminal: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    __table_args__ = (
        CheckConstraint("effect IN ('allow','deny')", name="ck_access_policy_rule_effect"),
        Index("ix_access_policy_rule_policy_priority", "policy_id", "priority"),
        Index("ix_access_policy_rule_permission", "permission_id"),
    )


class IdentityDelegation(Base, TimestampMixin):
    __tablename__ = "identity_delegations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False)
    membership_id: Mapped[str] = mapped_column(ForeignKey("organization_memberships.id", ondelete="RESTRICT"), nullable=False)
    scope_type: Mapped[str] = mapped_column(String(20), nullable=False, default="organization")
    branch_id: Mapped[str | None] = mapped_column(ForeignKey("branches.id", ondelete="RESTRICT"))
    delegator_identity_id: Mapped[str] = mapped_column(ForeignKey("identities.id", ondelete="RESTRICT"), nullable=False)
    delegate_identity_id: Mapped[str] = mapped_column(ForeignKey("identities.id", ondelete="RESTRICT"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    reason: Mapped[str | None] = mapped_column(String(1000))
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    approved_by_identity_id: Mapped[str | None] = mapped_column(ForeignKey("identities.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint("scope_type IN ('organization','branch')", name="ck_delegation_scope"),
        CheckConstraint("(scope_type = 'organization' AND branch_id IS NULL) OR (scope_type = 'branch' AND branch_id IS NOT NULL)", name="ck_delegation_branch_scope"),
        CheckConstraint("delegator_identity_id <> delegate_identity_id", name="ck_delegation_not_self"),
        CheckConstraint("valid_until > valid_from", name="ck_delegation_validity"),
        CheckConstraint("status IN ('pending','active','rejected','revoked','expired')", name="ck_delegation_status"),
        Index("ix_delegation_org_status_time", "organization_id", "status", "valid_from", "valid_until"),
        Index("ix_delegation_delegate", "delegate_identity_id", "status"),
    )


class DelegationPermission(Base):
    __tablename__ = "delegation_permissions"
    delegation_id: Mapped[str] = mapped_column(ForeignKey("identity_delegations.id", ondelete="CASCADE"), primary_key=True)
    permission_id: Mapped[str] = mapped_column(ForeignKey("permissions.id", ondelete="RESTRICT"), primary_key=True)


class AccessAuditLog(Base):
    __tablename__ = "access_audit_logs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organization_id: Mapped[str | None] = mapped_column(ForeignKey("organizations.id", ondelete="SET NULL"), index=True)
    identity_id: Mapped[str | None] = mapped_column(ForeignKey("identities.id", ondelete="SET NULL"), index=True)
    membership_id: Mapped[str | None] = mapped_column(ForeignKey("organization_memberships.id", ondelete="SET NULL"))
    permission_code: Mapped[str] = mapped_column(String(120), nullable=False)
    resource_type: Mapped[str | None] = mapped_column(String(100))
    resource_id: Mapped[str | None] = mapped_column(String(100))
    decision: Mapped[str] = mapped_column(String(12), nullable=False)
    decision_reason: Mapped[str] = mapped_column(String(180), nullable=False)
    policy_version: Mapped[int | None] = mapped_column()
    correlation_id: Mapped[str | None] = mapped_column(String(80))
    ip_address: Mapped[str | None] = mapped_column(String(64))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (
        CheckConstraint("decision IN ('allow','deny')", name="ck_access_audit_decision"),
        Index("ix_access_audit_org_time", "organization_id", "occurred_at"),
        Index("ix_access_audit_identity_time", "identity_id", "occurred_at"),
    )
