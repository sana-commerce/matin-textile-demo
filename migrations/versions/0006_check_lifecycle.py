"""Separate physical check custody state from financial allocation state."""
from alembic import op
import sqlalchemy as sa

revision = "0006_check_lifecycle"
down_revision = "0005_production"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("treasury_checks", sa.Column(
        "allocation_status", sa.String(24), nullable=False, server_default="unallocated"
    ))
    op.add_column("treasury_checks", sa.Column(
        "current_custodian", sa.String(180), nullable=True
    ))
    op.execute(
        "UPDATE treasury_checks SET current_custodian = "
        "CASE WHEN status = 'deposited' THEN 'bank' ELSE 'business_custody' END"
    )
    op.execute(
        "UPDATE treasury_checks SET allocation_status = "
        "CASE WHEN status = 'allocated' THEN 'allocated' "
        "WHEN status = 'partially_allocated' THEN 'partially_allocated' "
        "ELSE 'unallocated' END"
    )
    op.execute(
        "UPDATE treasury_checks SET status = 'in_custody' "
        "WHERE status IN ('allocated', 'partially_allocated')"
    )
    op.create_table(
        "treasury_check_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("check_id", sa.String(36), sa.ForeignKey("treasury_checks.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("event_code", sa.String(40), nullable=False),
        sa.Column("from_status", sa.String(24)),
        sa.Column("to_status", sa.String(24)),
        sa.Column("from_allocation_status", sa.String(24)),
        sa.Column("to_allocation_status", sa.String(24)),
        sa.Column("from_custodian", sa.String(180)),
        sa.Column("to_custodian", sa.String(180)),
        sa.Column("amount_minor", sa.BigInteger()),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor_user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("memo", sa.Text()),
    )
    op.create_index("ix_treasury_check_events_check_id", "treasury_check_events", ["check_id"])
    op.create_index("ix_treasury_check_events_check_time", "treasury_check_events", ["check_id", "occurred_at"])


def downgrade():
    op.drop_index("ix_treasury_check_events_check_time", table_name="treasury_check_events")
    op.drop_table("treasury_check_events")
    op.drop_column("treasury_checks", "current_custodian")
    op.drop_column("treasury_checks", "allocation_status")
