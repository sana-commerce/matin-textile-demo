"""Track outsourced production dispatch, subcontractor custody and partial returns."""
from alembic import op
import sqlalchemy as sa

revision = "0026_production_subcontractor_custody"
down_revision = "0025_inventory_counts"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "production_subcontractor_dispatches",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("production_order_id", sa.String(36), sa.ForeignKey("production_orders.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("operation_id", sa.String(36), sa.ForeignKey("production_operations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("subcontractor_person_id", sa.String(36), sa.ForeignKey("people.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("source_lot_id", sa.String(36), sa.ForeignKey("inventory_lots.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("custody_lot_id", sa.String(36), sa.ForeignKey("inventory_lots.id", ondelete="RESTRICT"), nullable=False, unique=True),
        sa.Column("dispatch_no", sa.String(100), nullable=False),
        sa.Column("dispatched_quantity", sa.Numeric(18, 3), nullable=False),
        sa.Column("returned_quantity", sa.Numeric(18, 3), nullable=False, server_default="0"),
        sa.Column("loss_quantity", sa.Numeric(18, 3), nullable=False, server_default="0"),
        sa.Column("service_charge_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("currency", sa.String(12), nullable=False, server_default="IRR"),
        sa.Column("status", sa.String(24), nullable=False, server_default="in_custody"),
        sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reconciled_at", sa.DateTime(timezone=True)),
        sa.Column("memo", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "dispatch_no", name="uq_prod_subcontract_dispatch_no"),
    )
    for col in ["organization_id", "production_order_id", "operation_id", "subcontractor_person_id"]:
        op.create_index(f"ix_production_subcontractor_dispatches_{col}", "production_subcontractor_dispatches", [col])
    op.create_table(
        "production_subcontractor_returns",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("dispatch_id", sa.String(36), sa.ForeignKey("production_subcontractor_dispatches.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("returned_lot_id", sa.String(36), sa.ForeignKey("inventory_lots.id", ondelete="RESTRICT"), unique=True),
        sa.Column("returned_quantity", sa.Numeric(18, 3), nullable=False),
        sa.Column("loss_quantity", sa.Numeric(18, 3), nullable=False, server_default="0"),
        sa.Column("returned_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("memo", sa.Text()),
    )
    op.create_index("ix_production_subcontractor_returns_dispatch_id", "production_subcontractor_returns", ["dispatch_id"])


def downgrade():
    op.drop_index("ix_production_subcontractor_returns_dispatch_id", table_name="production_subcontractor_returns")
    op.drop_table("production_subcontractor_returns")
    for col in ["subcontractor_person_id", "operation_id", "production_order_id", "organization_id"]:
        op.drop_index(f"ix_production_subcontractor_dispatches_{col}", table_name="production_subcontractor_dispatches")
    op.drop_table("production_subcontractor_dispatches")
