"""Add customer receipts and invoice settlement allocations."""
from alembic import op
import sqlalchemy as sa

revision = "0014_customer_receipts"
down_revision = "0013_sales_invoice_accounting"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sales_invoice_accounting_rules", sa.Column(
        "cash_account_id", sa.String(36),
        sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT"),
    ))
    op.add_column("sales_invoice_accounting_rules", sa.Column(
        "bank_account_id", sa.String(36),
        sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT"),
    ))
    op.create_table(
        "customer_receipts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("branch_id", sa.String(36), sa.ForeignKey("branches.id", ondelete="RESTRICT")),
        sa.Column("customer_account_id", sa.String(36), sa.ForeignKey("customer_accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("receipt_no", sa.String(100), nullable=False),
        sa.Column("receipt_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("method", sa.String(20), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(12), nullable=False),
        sa.Column("reference", sa.String(160)),
        sa.Column("memo", sa.Text()),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "receipt_no", name="uq_customer_receipt_org_no"),
    )
    op.create_index("ix_customer_receipts_organization_id", "customer_receipts", ["organization_id"])
    op.create_index("ix_customer_receipts_customer_account_id", "customer_receipts", ["customer_account_id"])
    op.create_table(
        "customer_receipt_allocations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("receipt_id", sa.String(36), sa.ForeignKey("customer_receipts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("invoice_id", sa.String(36), sa.ForeignKey("sales_invoices.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("journal_entry_id", sa.String(36), sa.ForeignKey("journal_entries.id", ondelete="RESTRICT"), nullable=False, unique=True),
        sa.Column("allocated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("allocated_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("memo", sa.Text()),
        sa.UniqueConstraint("receipt_id", "invoice_id", name="uq_receipt_invoice_allocation"),
    )
    op.create_index("ix_customer_receipt_allocations_receipt_id", "customer_receipt_allocations", ["receipt_id"])
    op.create_index("ix_customer_receipt_allocations_invoice_id", "customer_receipt_allocations", ["invoice_id"])


def downgrade():
    op.drop_index("ix_customer_receipt_allocations_invoice_id", table_name="customer_receipt_allocations")
    op.drop_index("ix_customer_receipt_allocations_receipt_id", table_name="customer_receipt_allocations")
    op.drop_table("customer_receipt_allocations")
    op.drop_index("ix_customer_receipts_customer_account_id", table_name="customer_receipts")
    op.drop_index("ix_customer_receipts_organization_id", table_name="customer_receipts")
    op.drop_table("customer_receipts")
    op.drop_column("sales_invoice_accounting_rules", "bank_account_id")
    op.drop_column("sales_invoice_accounting_rules", "cash_account_id")
