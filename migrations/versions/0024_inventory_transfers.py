"""Add controlled inter-location inventory transfers with an in-transit state."""
from alembic import op
import sqlalchemy as sa

revision = "0024_inventory_transfers"
down_revision = "0023_supplier_claims"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "inventory_transfers",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("transfer_no", sa.String(100), nullable=False),
        sa.Column("source_location_id", sa.String(36), sa.ForeignKey("stock_locations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("destination_location_id", sa.String(36), sa.ForeignKey("stock_locations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="draft"),
        sa.Column("dispatched_at", sa.DateTime(timezone=True)),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("memo", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "transfer_no", name="uq_inventory_transfer_org_no"),
    )
    op.create_index("ix_inventory_transfers_organization_id", "inventory_transfers", ["organization_id"])

    op.create_table(
        "inventory_transfer_lines",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("transfer_id", sa.String(36), sa.ForeignKey("inventory_transfers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_lot_id", sa.String(36), sa.ForeignKey("inventory_lots.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("quantity", sa.Numeric(18, 3), nullable=False),
        sa.Column("received_quantity", sa.Numeric(18, 3), nullable=False, server_default="0"),
        sa.UniqueConstraint("transfer_id", "source_lot_id", name="uq_inventory_transfer_lot"),
    )
    op.create_index("ix_inventory_transfer_lines_transfer_id", "inventory_transfer_lines", ["transfer_id"])

    op.create_table(
        "inventory_transfer_receipt_lines",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("transfer_line_id", sa.String(36), sa.ForeignKey("inventory_transfer_lines.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("destination_lot_id", sa.String(36), sa.ForeignKey("inventory_lots.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("quantity", sa.Numeric(18, 3), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("destination_lot_id", name="uq_inventory_transfer_receipt_destination_lot"),
    )
    op.create_index("ix_inventory_transfer_receipt_lines_transfer_line_id", "inventory_transfer_receipt_lines", ["transfer_line_id"])


def downgrade():
    op.drop_index("ix_inventory_transfer_receipt_lines_transfer_line_id", table_name="inventory_transfer_receipt_lines")
    op.drop_table("inventory_transfer_receipt_lines")
    op.drop_index("ix_inventory_transfer_lines_transfer_id", table_name="inventory_transfer_lines")
    op.drop_table("inventory_transfer_lines")
    op.drop_index("ix_inventory_transfers_organization_id", table_name="inventory_transfers")
    op.drop_table("inventory_transfers")
