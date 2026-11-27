"""Add per-database SANA instance registry for dedicated deployments."""
from alembic import op
import sqlalchemy as sa

revision = "0070_sana_instance_registry"
down_revision = "0069_access_admin_permissions"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "sana_instance",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("instance_code", sa.String(length=80), nullable=False, unique=True),
        sa.Column("display_name", sa.String(length=180), nullable=False),
        sa.Column("profile_code", sa.String(length=60), nullable=False),
        sa.Column("deployment_mode", sa.String(length=24), nullable=False),
        sa.Column("organization_id", sa.String(length=36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("business_id", sa.String(length=36), sa.ForeignKey("businesses.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("primary_branch_id", sa.String(length=36), sa.ForeignKey("branches.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="provisioned"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("id = 'primary'", name="ck_sana_instance_singleton"),
        sa.CheckConstraint(
            "deployment_mode IN ('cloud','customer_cloud','on_premises','hybrid')",
            name="ck_sana_instance_deployment_mode",
        ),
        sa.CheckConstraint(
            "status IN ('provisioned','active','suspended','decommissioned')",
            name="ck_sana_instance_status",
        ),
    )


def downgrade():
    op.drop_table("sana_instance")
