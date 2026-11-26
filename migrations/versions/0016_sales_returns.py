"""Add customer sales returns, inspection holds and credit notes."""
from alembic import op
import sqlalchemy as sa

revision = "0016_sales_returns"
down_revision = "0015_receivables_aging"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "sales_returns",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("branch_id", sa.String(36), sa.ForeignKey("branches.id", ondelete="RESTRICT")),
        sa.Column("invoice_id", sa.String(36), sa.ForeignKey("sales_invoices.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("location_id", sa.String(36), sa.ForeignKey("stock_locations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("return_no", sa.String(100), nullable=False),
        sa.Column("return_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="inspection_pending"),
        sa.Column("subtotal_minor", sa.BigInteger(), nullable=False),
        sa.Column("discount_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("taxable_minor", sa.BigInteger(), nullable=False),
        sa.Column("tax_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("total_minor", sa.BigInteger(), nullable=False),
        sa.Column("credit_journal_entry_id", sa.String(36), sa.ForeignKey("journal_entries.id", ondelete="RESTRICT"), unique=True),
        sa.Column("inspection_decision", sa.String(24)),
        sa.Column("inspection_reason", sa.Text()),
        sa.Column("inspected_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("inspected_at", sa.DateTime(timezone=True)),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "return_no", name="uq_sales_return_org_no"),
    )
    op.create_index("ix_sales_returns_organization_id", "sales_returns", ["organization_id"])
    op.create_index("ix_sales_returns_invoice_id", "sales_returns", ["invoice_id"])
    op.create_table(
        "sales_return_lines",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("sales_return_id", sa.String(36), sa.ForeignKey("sales_returns.id", ondelete="CASCADE"), nullable=False),
        sa.Column("invoice_line_id", sa.String(36), sa.ForeignKey("sales_invoice_lines.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("stock_item_id", sa.String(36), sa.ForeignKey("stock_items.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("inventory_lot_id", sa.String(36), sa.ForeignKey("inventory_lots.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("quantity", sa.Numeric(18, 3), nullable=False),
        sa.Column("gross_credit_minor", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_sales_return_lines_sales_return_id", "sales_return_lines", ["sales_return_id"])


def downgrade():
    op.drop_index("ix_sales_return_lines_sales_return_id", table_name="sales_return_lines")
    op.drop_table("sales_return_lines")
    op.drop_index("ix_sales_returns_invoice_id", table_name="sales_returns")
    op.drop_index("ix_sales_returns_organization_id", table_name="sales_returns")
    op.drop_table("sales_returns")
