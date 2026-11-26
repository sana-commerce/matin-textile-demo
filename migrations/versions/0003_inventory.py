"""Add stock catalog, physical lots, stock ledger and reservations."""
from alembic import op
import sqlalchemy as sa

revision = "0003_inventory"
down_revision = "0002_treasury_ledger"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "stock_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sku", sa.String(80), nullable=False),
        sa.Column("title", sa.String(240), nullable=False),
        sa.Column("item_type", sa.String(30), nullable=False, server_default="product"),
        sa.Column("base_unit", sa.String(20), nullable=False, server_default="meter"),
        sa.Column("tracks_lot", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("tracks_serial", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "sku", name="uq_stock_item_org_sku"),
    )
    op.create_index("ix_stock_items_organization_id", "stock_items", ["organization_id"])
    op.create_table(
        "stock_locations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("branch_id", sa.String(36), sa.ForeignKey("branches.id", ondelete="RESTRICT")),
        sa.Column("code", sa.String(60), nullable=False),
        sa.Column("name", sa.String(180), nullable=False),
        sa.Column("location_type", sa.String(30), nullable=False, server_default="warehouse"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "code", name="uq_stock_location_org_code"),
    )
    op.create_index("ix_stock_locations_organization_id", "stock_locations", ["organization_id"])
    op.create_table(
        "inventory_lots",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("stock_item_id", sa.String(36), sa.ForeignKey("stock_items.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("location_id", sa.String(36), sa.ForeignKey("stock_locations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("lot_code", sa.String(100), nullable=False),
        sa.Column("color_code", sa.String(80)),
        sa.Column("quantity_received", sa.Numeric(18, 3), nullable=False),
        sa.Column("quantity_on_hand", sa.Numeric(18, 3), nullable=False),
        sa.Column("quantity_reserved", sa.Numeric(18, 3), nullable=False, server_default="0"),
        sa.Column("quality_status", sa.String(24), nullable=False, server_default="available"),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("memo", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "lot_code", name="uq_inventory_lot_org_code"),
        sa.CheckConstraint("quantity_received > 0 AND quantity_on_hand >= 0 AND quantity_reserved >= 0 AND quantity_reserved <= quantity_on_hand", name="ck_inventory_lot_quantities"),
    )
    op.create_index("ix_inventory_lots_organization_id", "inventory_lots", ["organization_id"])
    op.create_index("ix_inventory_lots_stock_item_id", "inventory_lots", ["stock_item_id"])
    op.create_index("ix_inventory_lots_location_id", "inventory_lots", ["location_id"])
    op.create_index("ix_inventory_lot_item_location", "inventory_lots", ["stock_item_id", "location_id"])
    op.create_table(
        "inventory_movements",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("lot_id", sa.String(36), sa.ForeignKey("inventory_lots.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("movement_type", sa.String(30), nullable=False),
        sa.Column("quantity_delta", sa.Numeric(18, 3), nullable=False),
        sa.Column("from_location_id", sa.String(36), sa.ForeignKey("stock_locations.id", ondelete="RESTRICT")),
        sa.Column("to_location_id", sa.String(36), sa.ForeignKey("stock_locations.id", ondelete="RESTRICT")),
        sa.Column("source_type", sa.String(60)),
        sa.Column("source_id", sa.String(80)),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor_user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("memo", sa.Text()),
        sa.CheckConstraint("quantity_delta <> 0", name="ck_inventory_movement_nonzero"),
    )
    op.create_index("ix_inventory_movements_organization_id", "inventory_movements", ["organization_id"])
    op.create_index("ix_inventory_movements_lot_id", "inventory_movements", ["lot_id"])
    op.create_index("ix_inventory_movement_org_time", "inventory_movements", ["organization_id", "occurred_at"])
    op.create_table(
        "inventory_reservations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("lot_id", sa.String(36), sa.ForeignKey("inventory_lots.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("quantity", sa.Numeric(18, 3), nullable=False),
        sa.Column("reserved_for_type", sa.String(40), nullable=False),
        sa.Column("reserved_for_id", sa.String(80), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("quantity > 0", name="ck_inventory_reservation_positive"),
    )
    op.create_index("ix_inventory_reservations_organization_id", "inventory_reservations", ["organization_id"])
    op.create_index("ix_inventory_reservations_lot_id", "inventory_reservations", ["lot_id"])
    op.create_index("ix_inventory_reservation_org_status", "inventory_reservations", ["organization_id", "status"])


def downgrade():
    op.drop_table("inventory_reservations")
    op.drop_table("inventory_movements")
    op.drop_table("inventory_lots")
    op.drop_table("stock_locations")
    op.drop_table("stock_items")
