"""Add landed-cost allocations for accepted purchase receipts."""
from alembic import op
import sqlalchemy as sa

revision = "0033_purchase_landed"
down_revision = "0032_purchase_price_var"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("purchase_receipt_lines", sa.Column(
        "landed_cost_minor_per_unit", sa.Numeric(18, 6),
        nullable=False, server_default="0",
    ))
    op.create_table(
        "purchase_landed_costs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("receipt_id", sa.String(36), sa.ForeignKey("purchase_receipts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("reference", sa.String(120), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(12), nullable=False),
        sa.Column("journal_entry_id", sa.String(36), sa.ForeignKey("journal_entries.id", ondelete="RESTRICT"), nullable=False, unique=True),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "reference", name="uq_purchase_landed_cost_reference"),
    )
    op.create_index("ix_purchase_landed_costs_organization_id", "purchase_landed_costs", ["organization_id"])
    op.create_index("ix_purchase_landed_costs_receipt_id", "purchase_landed_costs", ["receipt_id"])
    op.create_table(
        "purchase_landed_cost_allocations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("landed_cost_id", sa.String(36), sa.ForeignKey("purchase_landed_costs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("receipt_line_id", sa.String(36), sa.ForeignKey("purchase_receipt_lines.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.UniqueConstraint("landed_cost_id", "receipt_line_id", name="uq_landed_cost_receipt_line"),
    )
    op.create_index("ix_purchase_landed_cost_allocations_landed_cost_id", "purchase_landed_cost_allocations", ["landed_cost_id"])


def downgrade():
    op.drop_index("ix_purchase_landed_cost_allocations_landed_cost_id", table_name="purchase_landed_cost_allocations")
    op.drop_table("purchase_landed_cost_allocations")
    op.drop_index("ix_purchase_landed_costs_receipt_id", table_name="purchase_landed_costs")
    op.drop_index("ix_purchase_landed_costs_organization_id", table_name="purchase_landed_costs")
    op.drop_table("purchase_landed_costs")
    op.drop_column("purchase_receipt_lines", "landed_cost_minor_per_unit")
