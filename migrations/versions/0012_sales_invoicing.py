"""Add sequential sales invoices with tax, discount, freight and commission snapshots."""
from alembic import op
import sqlalchemy as sa

revision = "0012_sales_invoicing"
down_revision = "0011_sales_credit_controls"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "sales_document_sequences",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("document_type", sa.String(24), nullable=False),
        sa.Column("fiscal_year", sa.Integer(), nullable=False),
        sa.Column("branch_key", sa.String(36), nullable=False, server_default="GLOBAL"),
        sa.Column("next_number", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "document_type", "fiscal_year", "branch_key", name="uq_sales_doc_sequence_scope"),
    )
    op.create_index("ix_sales_document_sequences_organization_id", "sales_document_sequences", ["organization_id"])
    op.create_table(
        "sales_invoices",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("branch_id", sa.String(36), sa.ForeignKey("branches.id", ondelete="RESTRICT")),
        sa.Column("sales_order_id", sa.String(36), sa.ForeignKey("sales_orders.id", ondelete="RESTRICT"), nullable=False, unique=True),
        sa.Column("customer_account_id", sa.String(36), sa.ForeignKey("customer_accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("invoice_no", sa.String(100), nullable=False),
        sa.Column("invoice_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="issued"),
        sa.Column("currency", sa.String(12), nullable=False),
        sa.Column("customer_name_snapshot", sa.String(240), nullable=False),
        sa.Column("subtotal_minor", sa.BigInteger(), nullable=False),
        sa.Column("discount_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("taxable_minor", sa.BigInteger(), nullable=False),
        sa.Column("tax_rate_bps", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tax_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("freight_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("total_minor", sa.BigInteger(), nullable=False),
        sa.Column("salesperson_person_id", sa.String(36), sa.ForeignKey("people.id", ondelete="SET NULL")),
        sa.Column("commission_rate_bps", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("commission_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("notes", sa.Text()),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "invoice_no", name="uq_sales_invoice_org_no"),
    )
    op.create_index("ix_sales_invoices_organization_id", "sales_invoices", ["organization_id"])
    op.create_index("ix_sales_invoices_customer_account_id", "sales_invoices", ["customer_account_id"])
    op.create_table(
        "sales_invoice_lines",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("invoice_id", sa.String(36), sa.ForeignKey("sales_invoices.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sales_order_line_id", sa.String(36), sa.ForeignKey("sales_order_lines.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("stock_item_id", sa.String(36), sa.ForeignKey("stock_items.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("description_snapshot", sa.String(300)),
        sa.Column("quantity", sa.Numeric(18, 3), nullable=False),
        sa.Column("unit_price_minor", sa.BigInteger(), nullable=False),
        sa.Column("line_total_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(12), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_sales_invoice_lines_invoice_id", "sales_invoice_lines", ["invoice_id"])


def downgrade():
    op.drop_index("ix_sales_invoice_lines_invoice_id", table_name="sales_invoice_lines")
    op.drop_table("sales_invoice_lines")
    op.drop_index("ix_sales_invoices_customer_account_id", table_name="sales_invoices")
    op.drop_index("ix_sales_invoices_organization_id", table_name="sales_invoices")
    op.drop_table("sales_invoices")
    op.drop_index("ix_sales_document_sequences_organization_id", table_name="sales_document_sequences")
    op.drop_table("sales_document_sequences")
