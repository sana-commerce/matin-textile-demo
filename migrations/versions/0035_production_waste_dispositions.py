"""Add production waste disposition classification and recovered scrap lots."""
from alembic import op
import sqlalchemy as sa

revision = "0035_prod_waste_dispo"
down_revision = "0034_return_landed_rev"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "production_waste_dispositions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("operation_id", sa.String(36), sa.ForeignKey("production_operations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("reference", sa.String(100), nullable=False),
        sa.Column("disposition", sa.String(24), nullable=False),
        sa.Column("quantity", sa.Numeric(18, 3), nullable=False),
        sa.Column("recovered_stock_item_id", sa.String(36), sa.ForeignKey("stock_items.id", ondelete="RESTRICT")),
        sa.Column("recovered_lot_id", sa.String(36), sa.ForeignKey("inventory_lots.id", ondelete="RESTRICT"), unique=True),
        sa.Column("reason", sa.String(500)),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "reference", name="uq_production_waste_org_reference"),
    )
    op.create_index("ix_production_waste_dispositions_organization_id", "production_waste_dispositions", ["organization_id"])
    op.create_index("ix_production_waste_dispositions_operation_id", "production_waste_dispositions", ["operation_id"])
    op.create_index("ix_production_waste_operation", "production_waste_dispositions", ["operation_id"])


def downgrade():
    op.drop_index("ix_production_waste_operation", table_name="production_waste_dispositions")
    op.drop_index("ix_production_waste_dispositions_operation_id", table_name="production_waste_dispositions")
    op.drop_index("ix_production_waste_dispositions_organization_id", table_name="production_waste_dispositions")
    op.drop_table("production_waste_dispositions")
