"""Add optional production WIP asset account to supplier accounting rules."""
from alembic import op
import sqlalchemy as sa

revision = "0028_supplier_wip_account"
down_revision = "0027_subcontractor_ap"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "supplier_accounting_rules",
        sa.Column(
            "production_wip_account_id",
            sa.String(36),
            sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )


def downgrade():
    op.drop_column("supplier_accounting_rules", "production_wip_account_id")
