"""Traceable physical returns of received goods to suppliers."""
from alembic import op
import sqlalchemy as sa

revision = "0021_supplier_returns"
down_revision = "0020_supplier_credit_notes"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "supplier_returns",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("supplier_account_id", sa.String(36), sa.ForeignKey("supplier_accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("return_no", sa.String(100), nullable=False),
        sa.Column("returned_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="draft"),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("memo", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "return_no", name="uq_supplier_return_org_no"),
    )
    op.create_index("ix_supplier_returns_organization_id", "supplier_returns", ["organization_id"])
    op.create_index("ix_supplier_returns_supplier_account_id", "supplier_returns", ["supplier_account_id"])
    op.create_table(
        "supplier_return_lines",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("supplier_return_id", sa.String(36), sa.ForeignKey("supplier_returns.id", ondelete="CASCADE"), nullable=False),
        sa.Column("inventory_lot_id", sa.String(36), sa.ForeignKey("inventory_lots.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("quantity", sa.Numeric(18, 3), nullable=False),
        sa.Column("reason", sa.String(300), nullable=False),
    )
    op.create_index("ix_supplier_return_lines_supplier_return_id", "supplier_return_lines", ["supplier_return_id"])


def downgrade():
    op.drop_index("ix_supplier_return_lines_supplier_return_id", table_name="supplier_return_lines")
    op.drop_table("supplier_return_lines")
    op.drop_index("ix_supplier_returns_supplier_account_id", table_name="supplier_returns")
    op.drop_index("ix_supplier_returns_organization_id", table_name="supplier_returns")
    op.drop_table("supplier_returns")
