"""Add configurable customer credit controls and order approvals."""
from alembic import op
import sqlalchemy as sa

revision = "0011_sales_credit_controls"
down_revision = "0010_bank_reconciliation"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "customer_accounts",
        sa.Column("credit_currency", sa.String(12), nullable=False, server_default="IRR"),
    )
    op.add_column(
        "customer_accounts",
        sa.Column("credit_control_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "sales_orders",
        sa.Column("credit_approval_status", sa.String(24), nullable=False, server_default="not_required"),
    )
    op.add_column(
        "sales_orders",
        sa.Column("credit_decided_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
    )
    op.add_column(
        "sales_orders",
        sa.Column("credit_decided_at", sa.DateTime(timezone=True)),
    )
    op.add_column(
        "sales_orders",
        sa.Column("credit_decision_reason", sa.Text()),
    )


def downgrade():
    op.drop_column("sales_orders", "credit_decision_reason")
    op.drop_column("sales_orders", "credit_decided_at")
    op.drop_column("sales_orders", "credit_decided_by")
    op.drop_column("sales_orders", "credit_approval_status")
    op.drop_column("customer_accounts", "credit_control_enabled")
    op.drop_column("customer_accounts", "credit_currency")
