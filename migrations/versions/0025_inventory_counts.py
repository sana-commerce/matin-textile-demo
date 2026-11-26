"""Add controlled inventory cycle counts and stock variance adjustments."""
from alembic import op
import sqlalchemy as sa

revision = "0025_inventory_counts"
down_revision = "0024_inventory_transfers"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "inventory_counts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("location_id", sa.String(36), sa.ForeignKey("stock_locations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("count_no", sa.String(100), nullable=False),
        sa.Column("scope_type", sa.String(16), nullable=False, server_default="location"),
        sa.Column("status", sa.String(24), nullable=False, server_default="open"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("posted_at", sa.DateTime(timezone=True)),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("memo", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "count_no", name="uq_inventory_count_org_no"),
    )
    op.create_index("ix_inventory_counts_organization_id", "inventory_counts", ["organization_id"])
    op.create_index("ix_inventory_counts_location_id", "inventory_counts", ["location_id"])

    op.create_table(
        "inventory_count_lines",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("count_id", sa.String(36), sa.ForeignKey("inventory_counts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("lot_id", sa.String(36), sa.ForeignKey("inventory_lots.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("system_quantity", sa.Numeric(18, 3), nullable=False),
        sa.Column("counted_quantity", sa.Numeric(18, 3)),
        sa.Column("variance_quantity", sa.Numeric(18, 3)),
        sa.Column("notes", sa.Text()),
        sa.Column("counted_at", sa.DateTime(timezone=True)),
        sa.Column("counted_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.UniqueConstraint("count_id", "lot_id", name="uq_inventory_count_lot"),
    )
    op.create_index("ix_inventory_count_lines_count_id", "inventory_count_lines", ["count_id"])


def downgrade():
    op.drop_index("ix_inventory_count_lines_count_id", table_name="inventory_count_lines")
    op.drop_table("inventory_count_lines")
    op.drop_index("ix_inventory_counts_location_id", table_name="inventory_counts")
    op.drop_index("ix_inventory_counts_organization_id", table_name="inventory_counts")
    op.drop_table("inventory_counts")
