"""Add purchase price variance account mapping."""
from alembic import op
import sqlalchemy as sa

revision = "0032_purchase_price_var"
down_revision = "0031_raw_material_inv"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("supplier_accounting_rules", sa.Column(
        "purchase_price_variance_account_id", sa.String(36),
        sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=True,
    ))


def downgrade():
    op.drop_column("supplier_accounting_rules", "purchase_price_variance_account_id")
