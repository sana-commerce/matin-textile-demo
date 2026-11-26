"""Add append-only reversals for received-check allocations."""
from alembic import op
import sqlalchemy as sa

revision = "0007_check_allocation_reversals"
down_revision = "0006_check_lifecycle"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "treasury_check_allocation_reversals",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "allocation_id", sa.String(36),
            sa.ForeignKey("treasury_check_allocations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reversed_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("reason", sa.String(300), nullable=False),
    )
    op.create_index(
        "ix_treasury_check_allocation_reversals_allocation_id",
        "treasury_check_allocation_reversals", ["allocation_id"],
    )


def downgrade():
    op.drop_index(
        "ix_treasury_check_allocation_reversals_allocation_id",
        table_name="treasury_check_allocation_reversals",
    )
    op.drop_table("treasury_check_allocation_reversals")
