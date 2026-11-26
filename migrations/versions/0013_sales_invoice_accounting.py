"""Add configurable sales invoice journal posting."""
from alembic import op
import sqlalchemy as sa

revision = "0013_sales_invoice_accounting"
down_revision = "0012_sales_invoicing"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "sales_invoices",
        sa.Column("accounting_journal_entry_id", sa.String(36),
                  sa.ForeignKey("journal_entries.id", ondelete="RESTRICT"), unique=True),
    )
    op.create_table(
        "sales_invoice_accounting_rules",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("receivable_account_id", sa.String(36), sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("sales_revenue_account_id", sa.String(36), sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("tax_payable_account_id", sa.String(36), sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT")),
        sa.Column("freight_revenue_account_id", sa.String(36), sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT")),
        sa.Column("commission_expense_account_id", sa.String(36), sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT")),
        sa.Column("commission_payable_account_id", sa.String(36), sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.drop_table("sales_invoice_accounting_rules")
    op.drop_column("sales_invoices", "accounting_journal_entry_id")
