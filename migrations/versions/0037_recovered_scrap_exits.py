"""Add recovered scrap sale and non-sale stock exit ledger."""
from alembic import op
import sqlalchemy as sa

revision = "0037_recovered_scrap_exits"
down_revision = "0036_prod_waste_acct"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "sales_invoice_accounting_rules",
        sa.Column("recovered_scrap_cogs_expense_account_id", sa.String(36),
                  sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=True),
    )
    op.create_table(
        "recovered_scrap_stock_exits",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("waste_disposition_id", sa.String(36), sa.ForeignKey("production_waste_dispositions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("lot_id", sa.String(36), sa.ForeignKey("inventory_lots.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("reference", sa.String(120), nullable=False),
        sa.Column("exit_type", sa.String(24), nullable=False),
        sa.Column("quantity", sa.Numeric(18, 3), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(12), nullable=False),
        sa.Column("invoice_id", sa.String(36), sa.ForeignKey("sales_invoices.id", ondelete="RESTRICT")),
        sa.Column("journal_entry_id", sa.String(36), sa.ForeignKey("journal_entries.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "reference", name="uq_recovered_scrap_exit_org_reference"),
    )
    op.create_index("ix_recovered_scrap_stock_exits_organization_id", "recovered_scrap_stock_exits", ["organization_id"])
    op.create_index("ix_recovered_scrap_stock_exits_waste_disposition_id", "recovered_scrap_stock_exits", ["waste_disposition_id"])
    op.create_index("ix_recovered_scrap_stock_exits_lot_id", "recovered_scrap_stock_exits", ["lot_id"])
    op.create_index("ix_recovered_scrap_exit_lot", "recovered_scrap_stock_exits", ["lot_id", "created_at"])


def downgrade():
    op.drop_index("ix_recovered_scrap_exit_lot", table_name="recovered_scrap_stock_exits")
    op.drop_index("ix_recovered_scrap_stock_exits_lot_id", table_name="recovered_scrap_stock_exits")
    op.drop_index("ix_recovered_scrap_stock_exits_waste_disposition_id", table_name="recovered_scrap_stock_exits")
    op.drop_index("ix_recovered_scrap_stock_exits_organization_id", table_name="recovered_scrap_stock_exits")
    op.drop_table("recovered_scrap_stock_exits")
    op.drop_column("sales_invoice_accounting_rules", "recovered_scrap_cogs_expense_account_id")
