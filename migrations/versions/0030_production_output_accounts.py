"""Add finished-goods and production-waste account mappings."""
from alembic import op
import sqlalchemy as sa

revision = "0030_production_output_accounts"
down_revision = "0029_production_output_inspection"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("supplier_accounting_rules", sa.Column(
        "finished_goods_inventory_account_id", sa.String(36),
        sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=True,
    ))
    op.add_column("supplier_accounting_rules", sa.Column(
        "production_waste_expense_account_id", sa.String(36),
        sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=True,
    ))


def downgrade():
    op.drop_column("supplier_accounting_rules", "production_waste_expense_account_id")
    op.drop_column("supplier_accounting_rules", "finished_goods_inventory_account_id")
