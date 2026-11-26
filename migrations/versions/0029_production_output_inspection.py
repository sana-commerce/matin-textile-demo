"""Add inspection audit fields to production output receipts."""
from alembic import op
import sqlalchemy as sa

revision = "0029_production_output_inspection"
down_revision = "0028_supplier_wip_account"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("production_output_receipts", sa.Column("inspected_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "production_output_receipts",
        sa.Column("inspected_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    op.add_column("production_output_receipts", sa.Column("inspection_memo", sa.Text(), nullable=True))


def downgrade():
    op.drop_column("production_output_receipts", "inspection_memo")
    op.drop_column("production_output_receipts", "inspected_by")
    op.drop_column("production_output_receipts", "inspected_at")
