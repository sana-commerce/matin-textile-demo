"""Distinguish receipt and issue dates for treasury checks."""
from alembic import op
import sqlalchemy as sa

revision = "0008_check_issue_timestamps"
down_revision = "0007_check_allocation_reversals"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column(
        "treasury_checks", "received_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=True,
    )
    op.add_column(
        "treasury_checks",
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        "UPDATE treasury_checks SET issued_at = received_at, received_at = NULL "
        "WHERE direction = 'issued'"
    )


def downgrade():
    op.execute(
        "UPDATE treasury_checks SET received_at = issued_at "
        "WHERE direction = 'issued' AND received_at IS NULL"
    )
    op.drop_column("treasury_checks", "issued_at")
    op.alter_column(
        "treasury_checks", "received_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=False,
    )
