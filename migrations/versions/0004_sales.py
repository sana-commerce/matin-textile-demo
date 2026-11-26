"""Add customer relationship, price lists and sales order workflow."""
from alembic import op
import sqlalchemy as sa

revision = "0004_sales"
down_revision = "0003_inventory"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "customer_accounts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("person_id", sa.String(36), sa.ForeignKey("people.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("account_code", sa.String(60), nullable=False),
        sa.Column("relationship_type", sa.String(30), nullable=False, server_default="customer"),
        sa.Column("relationship_status", sa.String(30), nullable=False, server_default="new"),
        sa.Column("credit_limit_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("payment_terms_days", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "account_code", name="uq_customer_account_org_code"),
        sa.UniqueConstraint("organization_id", "person_id", "relationship_type", name="uq_customer_account_person_type"),
        sa.CheckConstraint("credit_limit_minor >= 0 AND payment_terms_days >= 0", name="ck_customer_account_credit_terms"),
    )
    op.create_index("ix_customer_accounts_organization_id", "customer_accounts", ["organization_id"])

    op.create_table(
        "price_lists",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("code", sa.String(60), nullable=False),
        sa.Column("title", sa.String(180), nullable=False),
        sa.Column("currency", sa.String(12), nullable=False, server_default="IRR"),
        sa.Column("customer_account_id", sa.String(36), sa.ForeignKey("customer_accounts.id", ondelete="CASCADE")),
        sa.Column("valid_from", sa.DateTime(timezone=True)),
        sa.Column("valid_until", sa.DateTime(timezone=True)),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "code", name="uq_price_list_org_code"),
    )
    op.create_index("ix_price_lists_organization_id", "price_lists", ["organization_id"])

    op.create_table(
        "price_list_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("price_list_id", sa.String(36), sa.ForeignKey("price_lists.id", ondelete="CASCADE"), nullable=False),
        sa.Column("stock_item_id", sa.String(36), sa.ForeignKey("stock_items.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("minimum_quantity", sa.Numeric(18, 3), nullable=False, server_default="1"),
        sa.Column("unit_price_minor", sa.BigInteger(), nullable=False),
        sa.UniqueConstraint("price_list_id", "stock_item_id", "minimum_quantity", name="uq_price_list_item_tier"),
        sa.CheckConstraint("minimum_quantity > 0 AND unit_price_minor >= 0", name="ck_price_list_item_values"),
    )
    op.create_index("ix_price_list_items_price_list_id", "price_list_items", ["price_list_id"])
    op.create_index("ix_price_list_items_stock_item_id", "price_list_items", ["stock_item_id"])

    op.create_table(
        "sales_orders",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("branch_id", sa.String(36), sa.ForeignKey("branches.id", ondelete="RESTRICT")),
        sa.Column("customer_account_id", sa.String(36), sa.ForeignKey("customer_accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("order_no", sa.String(80), nullable=False),
        sa.Column("order_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("currency", sa.String(12), nullable=False, server_default="IRR"),
        sa.Column("status", sa.String(24), nullable=False, server_default="draft"),
        sa.Column("subtotal_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("total_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("requested_delivery_at", sa.DateTime(timezone=True)),
        sa.Column("notes", sa.Text()),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "order_no", name="uq_sales_order_org_no"),
        sa.CheckConstraint("subtotal_minor >= 0 AND total_minor >= 0", name="ck_sales_order_totals"),
    )
    op.create_index("ix_sales_orders_organization_id", "sales_orders", ["organization_id"])
    op.create_index("ix_sales_orders_customer_account_id", "sales_orders", ["customer_account_id"])

    op.create_table(
        "sales_order_lines",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("sales_order_id", sa.String(36), sa.ForeignKey("sales_orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("stock_item_id", sa.String(36), sa.ForeignKey("stock_items.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("description", sa.String(300)),
        sa.Column("quantity", sa.Numeric(18, 3), nullable=False),
        sa.Column("unit_price_minor", sa.BigInteger(), nullable=False),
        sa.Column("line_total_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(12), nullable=False, server_default="IRR"),
        sa.CheckConstraint("quantity > 0 AND unit_price_minor >= 0 AND line_total_minor >= 0", name="ck_sales_order_line_values"),
    )
    op.create_index("ix_sales_order_lines_sales_order_id", "sales_order_lines", ["sales_order_id"])
    op.create_index("ix_sales_order_lines_stock_item_id", "sales_order_lines", ["stock_item_id"])

    op.create_table(
        "sales_order_line_reservations",
        sa.Column("sales_order_line_id", sa.String(36), sa.ForeignKey("sales_order_lines.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("inventory_reservation_id", sa.String(36), sa.ForeignKey("inventory_reservations.id", ondelete="RESTRICT"), primary_key=True),
    )


def downgrade():
    op.drop_table("sales_order_line_reservations")
    op.drop_table("sales_order_lines")
    op.drop_table("sales_orders")
    op.drop_table("price_list_items")
    op.drop_table("price_lists")
    op.drop_table("customer_accounts")
