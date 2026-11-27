"""Add explicit organization/branch scope to access delegations."""
from alembic import op
import sqlalchemy as sa

revision = "0068_delegation_scope"
down_revision = "0067_access_control_core"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "identity_delegations",
        sa.Column("scope_type", sa.String(20), nullable=False, server_default="organization"),
    )
    op.add_column(
        "identity_delegations",
        sa.Column("branch_id", sa.String(36), nullable=True),
    )
    op.create_foreign_key(
        "fk_identity_delegations_branch_id_branches",
        "identity_delegations", "branches", ["branch_id"], ["id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        "ck_delegation_scope", "identity_delegations",
        "scope_type IN ('organization','branch')",
    )
    op.create_check_constraint(
        "ck_delegation_branch_scope", "identity_delegations",
        "(scope_type = 'organization' AND branch_id IS NULL) OR "
        "(scope_type = 'branch' AND branch_id IS NOT NULL)",
    )
    op.create_index(
        "ix_identity_delegations_branch_id", "identity_delegations", ["branch_id"]
    )
    op.alter_column("identity_delegations", "scope_type", server_default=None)


def downgrade():
    op.drop_index("ix_identity_delegations_branch_id", table_name="identity_delegations")
    op.drop_constraint("ck_delegation_branch_scope", "identity_delegations", type_="check")
    op.drop_constraint("ck_delegation_scope", "identity_delegations", type_="check")
    op.drop_constraint(
        "fk_identity_delegations_branch_id_branches",
        "identity_delegations", type_="foreignkey",
    )
    op.drop_column("identity_delegations", "branch_id")
    op.drop_column("identity_delegations", "scope_type")
