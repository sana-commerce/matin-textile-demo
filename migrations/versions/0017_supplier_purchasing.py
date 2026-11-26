"""Add supplier accounts, purchase orders and physical goods receipts."""
from alembic import op
import sqlalchemy as sa

revision = "0017_supplier_purchasing"
down_revision = "0016_sales_returns"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "supplier_accounts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("person_id", sa.String(36), sa.ForeignKey("people.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("account_code", sa.String(60), nullable=False),
        sa.Column("supplier_type", sa.String(40), nullable=False, server_default="supplier"),
        sa.Column("payment_terms_days", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("currency", sa.String(12), nullable=False, server_default="IRR"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("memo", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "account_code", name="uq_supplier_org_code"),
        sa.UniqueConstraint("organization_id", "person_id", name="uq_supplier_org_person"),
    )
    op.create_index("ix_supplier_accounts_organization_id", "supplier_accounts", ["organization_id"])

    op.create_table(
        "purchase_orders",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("branch_id", sa.String(36), sa.ForeignKey("branches.id", ondelete="RESTRICT")),
        sa.Column("supplier_account_id", sa.String(36), sa.ForeignKey("supplier_accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("order_no", sa.String(100), nullable=False),
        sa.Column("order_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expected_at", sa.DateTime(timezone=True)),
        sa.Column("currency", sa.String(12), nullable=False, server_default="IRR"),
        sa.Column("status", sa.String(24), nullable=False, server_default="draft"),
        sa.Column("subtotal_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("notes", sa.Text()),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "order_no", name="uq_purchase_order_org_no"),
    )
    op.create_index("ix_purchase_orders_organization_id", "purchase_orders", ["organization_id"])
    op.create_index("ix_purchase_orders_supplier_account_id", "purchase_orders", ["supplier_account_id"])

    op.create_table(
        "purchase_order_lines",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("purchase_order_id", sa.String(36), sa.ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("stock_item_id", sa.String(36), sa.ForeignKey("stock_items.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("description", sa.String(300)),
        sa.Column("ordered_quantity", sa.Numeric(18, 3), nullable=False),
        sa.Column("unit_price_minor", sa.BigInteger(), nullable=False),
        sa.Column("line_total_minor", sa.BigInteger(), nullable=False),
    )
    op.create_index("ix_purchase_order_lines_purchase_order_id", "purchase_order_lines", ["purchase_order_id"])

    op.create_table(
        "purchase_receipts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("purchase_order_id", sa.String(36), sa.ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("receipt_no", sa.String(100), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="inspection_pending"),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("notes", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "receipt_no", name="uq_purchase_receipt_org_no"),
    )
    op.create_index("ix_purchase_receipts_organization_id", "purchase_receipts", ["organization_id"])
    op.create_index("ix_purchase_receipts_purchase_order_id", "purchase_receipts", ["purchase_order_id"])

    op.create_table(
        "purchase_receipt_lines",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("receipt_id", sa.String(36), sa.ForeignKey("purchase_receipts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("purchase_order_line_id", sa.String(36), sa.ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("stock_item_id", sa.String(36), sa.ForeignKey("stock_items.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("inventory_lot_id", sa.String(36), sa.ForeignKey("inventory_lots.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("quantity", sa.Numeric(18, 3), nullable=False),
        sa.Column("accepted_quantity", sa.Numeric(18, 3), nullable=False, server_default="0"),
        sa.Column("rejected_quantity", sa.Numeric(18, 3), nullable=False, server_default="0"),
        sa.Column("unit_cost_minor", sa.BigInteger(), nullable=False),
    )
    op.create_index("ix_purchase_receipt_lines_receipt_id", "purchase_receipt_lines", ["receipt_id"])


def downgrade():
    op.drop_index("ix_purchase_receipt_lines_receipt_id", table_name="purchase_receipt_lines")
    op.drop_table("purchase_receipt_lines")
    op.drop_index("ix_purchase_receipts_purchase_order_id", table_name="purchase_receipts")
    op.drop_index("ix_purchase_receipts_organization_id", table_name="purchase_receipts")
    op.drop_table("purchase_receipts")
    op.drop_index("ix_purchase_order_lines_purchase_order_id", table_name="purchase_order_lines")
    op.drop_table("purchase_order_lines")
    op.drop_index("ix_purchase_orders_supplier_account_id", table_name="purchase_orders")
    op.drop_index("ix_purchase_orders_organization_id", table_name="purchase_orders")
    op.drop_table("purchase_orders")
    op.drop_index("ix_supplier_accounts_organization_id", table_name="supplier_accounts")
    op.drop_table("supplier_accounts")
