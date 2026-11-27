"""Add organization membership, scoped role assignments, policy and delegation."""
from alembic import op
import sqlalchemy as sa

revision = "0067_access_control_core"
down_revision = "0066_identity_security_core"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "organization_memberships",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("identity_id", sa.String(36), sa.ForeignKey("identities.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="invited"),
        sa.Column("membership_code", sa.String(80)),
        sa.Column("joined_at", sa.DateTime(timezone=True)),
        sa.Column("suspended_at", sa.DateTime(timezone=True)),
        sa.Column("ended_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("identity_id", "organization_id", name="uq_org_membership_identity_org"),
        sa.CheckConstraint("status IN ('invited','active','suspended','left','revoked')", name="ck_org_membership_status"),
    )
    op.create_index("ix_organization_memberships_organization_id", "organization_memberships", ["organization_id"])
    op.create_index("ix_org_membership_org_status", "organization_memberships", ["organization_id", "status"])

    op.create_table(
        "membership_role_assignments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("membership_id", sa.String(36), sa.ForeignKey("organization_memberships.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role_id", sa.String(36), sa.ForeignKey("roles.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("scope_type", sa.String(20), nullable=False, server_default="organization"),
        sa.Column("branch_id", sa.String(36), sa.ForeignKey("branches.id", ondelete="RESTRICT")),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("valid_from", sa.DateTime(timezone=True)),
        sa.Column("valid_until", sa.DateTime(timezone=True)),
        sa.Column("assigned_by_identity_id", sa.String(36), sa.ForeignKey("identities.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("scope_type IN ('organization','branch')", name="ck_membership_role_scope"),
        sa.CheckConstraint("(scope_type = 'organization' AND branch_id IS NULL) OR (scope_type = 'branch' AND branch_id IS NOT NULL)", name="ck_membership_role_branch_scope"),
        sa.CheckConstraint("status IN ('active','suspended','revoked','expired')", name="ck_membership_role_status"),
        sa.CheckConstraint("valid_until IS NULL OR valid_from IS NULL OR valid_until >= valid_from", name="ck_membership_role_validity"),
    )
    op.create_index("ix_membership_role_assignments_membership_id", "membership_role_assignments", ["membership_id"])
    op.create_index("ix_membership_role_assignments_role_id", "membership_role_assignments", ["role_id"])
    op.create_index("ix_membership_role_assignments_branch_id", "membership_role_assignments", ["branch_id"])
    op.create_index("ix_membership_role_active", "membership_role_assignments", ["membership_id", "status", "scope_type"])

    op.create_table(
        "access_policies",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="CASCADE")),
        sa.Column("policy_code", sa.String(100), nullable=False),
        sa.Column("title", sa.String(180), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("organization_id", "policy_code", name="uq_access_policy_org_code"),
        sa.CheckConstraint("status IN ('draft','active','disabled','archived')", name="ck_access_policy_status"),
        sa.CheckConstraint("version > 0", name="ck_access_policy_version"),
    )
    op.create_index("ix_access_policies_organization_id", "access_policies", ["organization_id"])
    op.create_index("ix_access_policy_org_status_priority", "access_policies", ["organization_id", "status", "priority"])

    op.create_table(
        "access_policy_rules",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("policy_id", sa.String(36), sa.ForeignKey("access_policies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("permission_id", sa.String(36), sa.ForeignKey("permissions.id", ondelete="CASCADE")),
        sa.Column("resource_pattern", sa.String(180), nullable=False, server_default="*"),
        sa.Column("action_pattern", sa.String(80), nullable=False, server_default="*"),
        sa.Column("effect", sa.String(10), nullable=False),
        sa.Column("condition_json", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("is_terminal", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("effect IN ('allow','deny')", name="ck_access_policy_rule_effect"),
    )
    op.create_index("ix_access_policy_rules_policy_id", "access_policy_rules", ["policy_id"])
    op.create_index("ix_access_policy_rule_policy_priority", "access_policy_rules", ["policy_id", "priority"])
    op.create_index("ix_access_policy_rule_permission", "access_policy_rules", ["permission_id"])

    op.create_table(
        "identity_delegations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("membership_id", sa.String(36), sa.ForeignKey("organization_memberships.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("delegator_identity_id", sa.String(36), sa.ForeignKey("identities.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("delegate_identity_id", sa.String(36), sa.ForeignKey("identities.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("reason", sa.String(1000)),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("approved_by_identity_id", sa.String(36), sa.ForeignKey("identities.id", ondelete="SET NULL")),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("delegator_identity_id <> delegate_identity_id", name="ck_delegation_not_self"),
        sa.CheckConstraint("valid_until > valid_from", name="ck_delegation_validity"),
        sa.CheckConstraint("status IN ('pending','active','rejected','revoked','expired')", name="ck_delegation_status"),
    )
    op.create_index("ix_identity_delegations_organization_id", "identity_delegations", ["organization_id"])
    op.create_index("ix_identity_delegations_membership_id", "identity_delegations", ["membership_id"])
    op.create_index("ix_identity_delegations_delegator_identity_id", "identity_delegations", ["delegator_identity_id"])
    op.create_index("ix_identity_delegations_delegate_identity_id", "identity_delegations", ["delegate_identity_id"])
    op.create_index("ix_delegation_org_status_time", "identity_delegations", ["organization_id", "status", "valid_from", "valid_until"])
    op.create_index("ix_delegation_delegate", "identity_delegations", ["delegate_identity_id", "status"])

    op.create_table(
        "delegation_permissions",
        sa.Column("delegation_id", sa.String(36), sa.ForeignKey("identity_delegations.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("permission_id", sa.String(36), sa.ForeignKey("permissions.id", ondelete="RESTRICT"), primary_key=True),
    )

    op.create_table(
        "access_audit_logs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="SET NULL")),
        sa.Column("identity_id", sa.String(36), sa.ForeignKey("identities.id", ondelete="SET NULL")),
        sa.Column("membership_id", sa.String(36), sa.ForeignKey("organization_memberships.id", ondelete="SET NULL")),
        sa.Column("permission_code", sa.String(120), nullable=False),
        sa.Column("resource_type", sa.String(100)),
        sa.Column("resource_id", sa.String(100)),
        sa.Column("decision", sa.String(12), nullable=False),
        sa.Column("decision_reason", sa.String(180), nullable=False),
        sa.Column("policy_version", sa.Integer()),
        sa.Column("correlation_id", sa.String(80)),
        sa.Column("ip_address", sa.String(64)),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("decision IN ('allow','deny')", name="ck_access_audit_decision"),
    )
    op.create_index("ix_access_audit_logs_organization_id", "access_audit_logs", ["organization_id"])
    op.create_index("ix_access_audit_logs_identity_id", "access_audit_logs", ["identity_id"])
    op.create_index("ix_access_audit_logs_membership_id", "access_audit_logs", ["membership_id"])
    op.create_index("ix_access_audit_org_time", "access_audit_logs", ["organization_id", "occurred_at"])
    op.create_index("ix_access_audit_identity_time", "access_audit_logs", ["identity_id", "occurred_at"])


def downgrade():
    op.drop_table("access_audit_logs")
    op.drop_table("delegation_permissions")
    op.drop_table("identity_delegations")
    op.drop_table("access_policy_rules")
    op.drop_table("access_policies")
    op.drop_table("membership_role_assignments")
    op.drop_table("organization_memberships")
