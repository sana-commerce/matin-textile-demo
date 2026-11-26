"""Add raw-material inventory account mapping."""
from alembic import op
import sqlalchemy as sa

revision = "0031_raw_material_inventory_account"
down_revision = "0030_production_output_accounts"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("supplier_accounting_rules", sa.Column(
        "raw_material_inventory_account_id", sa.String(36),
        sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=True,
    ))


def downgrade():
    op.drop_column("supplier_accounting_rules", "raw_material_inventory_account_id")
