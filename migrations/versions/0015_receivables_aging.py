"""Add invoice due dates for receivables aging."""
from alembic import op
import sqlalchemy as sa

revision = "0015_receivables_aging"
down_revision = "0014_customer_receipts"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "sales_invoices",
        sa.Column("due_date", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        "UPDATE sales_invoices SET due_date = invoice_date WHERE due_date IS NULL"
    )
    op.alter_column("sales_invoices", "due_date", nullable=False)


def downgrade():
    op.drop_column("sales_invoices", "due_date")
