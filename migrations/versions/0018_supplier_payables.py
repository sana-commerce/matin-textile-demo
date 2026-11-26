"""Supplier bills, AP journal recognition and payment allocations."""
from alembic import op
import sqlalchemy as sa

revision = "0018_supplier_payables"
down_revision = "0017_supplier_purchasing"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("supplier_accounting_rules",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("accounts_payable_account_id", sa.String(36), sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("purchase_expense_account_id", sa.String(36), sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("tax_receivable_account_id", sa.String(36), sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT")),
        sa.Column("cash_account_id", sa.String(36), sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT")),
        sa.Column("bank_account_id", sa.String(36), sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False))
    op.create_table("supplier_bills",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("supplier_account_id", sa.String(36), sa.ForeignKey("supplier_accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("purchase_order_id", sa.String(36), sa.ForeignKey("purchase_orders.id", ondelete="RESTRICT")),
        sa.Column("supplier_invoice_no", sa.String(100), nullable=False),
        sa.Column("invoice_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("due_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("currency", sa.String(12), nullable=False),
        sa.Column("subtotal_minor", sa.BigInteger(), nullable=False),
        sa.Column("tax_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("total_minor", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="draft"),
        sa.Column("accounting_journal_entry_id", sa.String(36), sa.ForeignKey("journal_entries.id", ondelete="RESTRICT"), unique=True),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("memo", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "supplier_account_id", "supplier_invoice_no", name="uq_supplier_bill_invoice_no"))
    op.create_index("ix_supplier_bills_organization_id", "supplier_bills", ["organization_id"])
    op.create_index("ix_supplier_bills_supplier_account_id", "supplier_bills", ["supplier_account_id"])
    op.create_table("supplier_bill_lines",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("supplier_bill_id", sa.String(36), sa.ForeignKey("supplier_bills.id", ondelete="CASCADE"), nullable=False),
        sa.Column("purchase_order_line_id", sa.String(36), sa.ForeignKey("purchase_order_lines.id", ondelete="RESTRICT")),
        sa.Column("description", sa.String(300), nullable=False),
        sa.Column("quantity", sa.Numeric(18,3), nullable=False),
        sa.Column("unit_price_minor", sa.BigInteger(), nullable=False),
        sa.Column("line_total_minor", sa.BigInteger(), nullable=False))
    op.create_index("ix_supplier_bill_lines_supplier_bill_id", "supplier_bill_lines", ["supplier_bill_id"])
    op.create_table("supplier_payments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("supplier_account_id", sa.String(36), sa.ForeignKey("supplier_accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("payment_no", sa.String(100), nullable=False),
        sa.Column("payment_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(12), nullable=False),
        sa.Column("method", sa.String(24), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="posted"),
        sa.Column("accounting_journal_entry_id", sa.String(36), sa.ForeignKey("journal_entries.id", ondelete="RESTRICT"), unique=True),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("memo", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "payment_no", name="uq_supplier_payment_org_no"))
    op.create_index("ix_supplier_payments_organization_id", "supplier_payments", ["organization_id"])
    op.create_index("ix_supplier_payments_supplier_account_id", "supplier_payments", ["supplier_account_id"])
    op.create_table("supplier_payment_allocations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("payment_id", sa.String(36), sa.ForeignKey("supplier_payments.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("supplier_bill_id", sa.String(36), sa.ForeignKey("supplier_bills.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.UniqueConstraint("payment_id", "supplier_bill_id", name="uq_supplier_payment_bill"))
    op.create_index("ix_supplier_payment_allocations_payment_id", "supplier_payment_allocations", ["payment_id"])
    op.create_index("ix_supplier_payment_allocations_supplier_bill_id", "supplier_payment_allocations", ["supplier_bill_id"])


def downgrade():
    op.drop_index("ix_supplier_payment_allocations_supplier_bill_id", table_name="supplier_payment_allocations")
    op.drop_index("ix_supplier_payment_allocations_payment_id", table_name="supplier_payment_allocations")
    op.drop_table("supplier_payment_allocations")
    op.drop_index("ix_supplier_payments_supplier_account_id", table_name="supplier_payments")
    op.drop_index("ix_supplier_payments_organization_id", table_name="supplier_payments")
    op.drop_table("supplier_payments")
    op.drop_index("ix_supplier_bill_lines_supplier_bill_id", table_name="supplier_bill_lines")
    op.drop_table("supplier_bill_lines")
    op.drop_index("ix_supplier_bills_supplier_account_id", table_name="supplier_bills")
    op.drop_index("ix_supplier_bills_organization_id", table_name="supplier_bills")
    op.drop_table("supplier_bills")
    op.drop_table("supplier_accounting_rules")
