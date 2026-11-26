"""Add production orders, routed operations and inspected output receipts."""
from alembic import op
import sqlalchemy as sa

revision = "0005_production"
down_revision = "0004_sales"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "production_orders",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("branch_id", sa.String(36), sa.ForeignKey("branches.id", ondelete="RESTRICT")),
        sa.Column("order_no", sa.String(80), nullable=False),
        sa.Column("output_stock_item_id", sa.String(36), sa.ForeignKey("stock_items.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("sales_order_id", sa.String(36), sa.ForeignKey("sales_orders.id", ondelete="SET NULL")),
        sa.Column("planned_quantity", sa.Numeric(18, 3), nullable=False),
        sa.Column("completed_quantity", sa.Numeric(18, 3), nullable=False, server_default="0"),
        sa.Column("base_unit", sa.String(20), nullable=False, server_default="meter"),
        sa.Column("status", sa.String(24), nullable=False, server_default="draft"),
        sa.Column("planned_start_at", sa.DateTime(timezone=True)),
        sa.Column("due_at", sa.DateTime(timezone=True)),
        sa.Column("notes", sa.Text()),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "order_no", name="uq_production_order_org_no"),
        sa.CheckConstraint("planned_quantity > 0 AND completed_quantity >= 0", name="ck_production_order_quantities"),
    )
    op.create_index("ix_production_orders_organization_id", "production_orders", ["organization_id"])

    op.create_table(
        "production_operations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("production_order_id", sa.String(36), sa.ForeignKey("production_orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sequence_no", sa.Integer(), nullable=False),
        sa.Column("operation_code", sa.String(60), nullable=False),
        sa.Column("title", sa.String(180), nullable=False),
        sa.Column("processing_type", sa.String(40), nullable=False),
        sa.Column("processor_person_id", sa.String(36), sa.ForeignKey("people.id", ondelete="SET NULL")),
        sa.Column("is_outsourced", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("actual_input_quantity", sa.Numeric(18, 3)),
        sa.Column("output_quantity", sa.Numeric(18, 3)),
        sa.Column("waste_quantity", sa.Numeric(18, 3)),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("notes", sa.Text()),
        sa.UniqueConstraint("production_order_id", "sequence_no", name="uq_production_operation_sequence"),
    )
    op.create_index("ix_production_operations_production_order_id", "production_operations", ["production_order_id"])

    op.create_table(
        "production_material_requirements",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("production_order_id", sa.String(36), sa.ForeignKey("production_orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("stock_item_id", sa.String(36), sa.ForeignKey("stock_items.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("required_quantity", sa.Numeric(18, 3), nullable=False),
        sa.Column("issued_quantity", sa.Numeric(18, 3), nullable=False, server_default="0"),
        sa.Column("base_unit", sa.String(20), nullable=False, server_default="meter"),
        sa.CheckConstraint("required_quantity > 0 AND issued_quantity >= 0", name="ck_production_material_quantities"),
    )
    op.create_index("ix_production_material_requirements_production_order_id", "production_material_requirements", ["production_order_id"])

    op.create_table(
        "production_output_receipts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("production_order_id", sa.String(36), sa.ForeignKey("production_orders.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("operation_id", sa.String(36), sa.ForeignKey("production_operations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("inventory_lot_id", sa.String(36), sa.ForeignKey("inventory_lots.id", ondelete="RESTRICT"), nullable=False, unique=True),
        sa.Column("quantity", sa.Numeric(18, 3), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("quality_status", sa.String(24), nullable=False, server_default="pending_inspection"),
        sa.CheckConstraint("quantity > 0", name="ck_production_output_positive"),
    )
    op.create_index("ix_production_output_receipts_production_order_id", "production_output_receipts", ["production_order_id"])


def downgrade():
    op.drop_table("production_output_receipts")
    op.drop_table("production_material_requirements")
    op.drop_table("production_operations")
    op.drop_table("production_orders")
