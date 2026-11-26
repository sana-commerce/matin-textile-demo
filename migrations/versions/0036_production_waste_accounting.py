"""Add production waste accounting valuation and recoverable scrap mapping."""
from alembic import op
import sqlalchemy as sa

revision = "0036_prod_waste_acct"
down_revision = "0035_prod_waste_dispo"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "supplier_accounting_rules",
        sa.Column("recoverable_waste_inventory_account_id", sa.String(36),
                  sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=True),
    )
    op.add_column("production_waste_dispositions", sa.Column("valuation_amount_minor", sa.BigInteger(), nullable=True))
    op.add_column("production_waste_dispositions", sa.Column("currency", sa.String(12), nullable=True))
    op.add_column(
        "production_waste_dispositions",
        sa.Column("accounting_journal_entry_id", sa.String(36),
                  sa.ForeignKey("journal_entries.id", ondelete="RESTRICT"), nullable=True, unique=True),
    )


def downgrade():
    op.drop_column("production_waste_dispositions", "accounting_journal_entry_id")
    op.drop_column("production_waste_dispositions", "currency")
    op.drop_column("production_waste_dispositions", "valuation_amount_minor")
    op.drop_column("supplier_accounting_rules", "recoverable_waste_inventory_account_id")
