"""Add received-check supplier endorsement and acknowledgment lifecycle."""
from alembic import op
import sqlalchemy as sa

revision = "0054_received_check_transfer"
down_revision = "0053_account_currency_trigger"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "supplier_accounting_rules",
        sa.Column("received_check_account_id", sa.String(36),
                  sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=True),
    )
    op.create_table(
        "treasury_check_transfers",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("check_id", sa.String(36), sa.ForeignKey("treasury_checks.id", ondelete="RESTRICT"), nullable=False, unique=True),
        sa.Column("supplier_account_id", sa.String(36), sa.ForeignKey("supplier_accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(12), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="delivered"),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("bounced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("supplier_payment_id", sa.String(36), sa.ForeignKey("supplier_payments.id", ondelete="RESTRICT"), nullable=True, unique=True),
        sa.Column("settlement_journal_entry_id", sa.String(36), sa.ForeignKey("journal_entries.id", ondelete="RESTRICT"), nullable=True, unique=True),
        sa.Column("reversal_journal_entry_id", sa.String(36), sa.ForeignKey("journal_entries.id", ondelete="RESTRICT"), nullable=True, unique=True),
        sa.Column("evidence_reference", sa.String(240), nullable=True),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("memo", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_treasury_check_transfers_organization_id", "treasury_check_transfers", ["organization_id"])
    op.create_index("ix_treasury_check_transfers_supplier_account_id", "treasury_check_transfers", ["supplier_account_id"])
    op.create_table(
        "treasury_check_transfer_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("transfer_id", sa.String(36), sa.ForeignKey("treasury_check_transfers.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("event_code", sa.String(40), nullable=False),
        sa.Column("from_status", sa.String(24), nullable=True),
        sa.Column("to_status", sa.String(24), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor_user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("evidence_reference", sa.String(240), nullable=True),
        sa.Column("memo", sa.Text(), nullable=True),
    )
    op.create_index("ix_treasury_check_transfer_events_transfer_id", "treasury_check_transfer_events", ["transfer_id"])


def downgrade():
    op.drop_index("ix_treasury_check_transfer_events_transfer_id", table_name="treasury_check_transfer_events")
    op.drop_table("treasury_check_transfer_events")
    op.drop_index("ix_treasury_check_transfers_supplier_account_id", table_name="treasury_check_transfers")
    op.drop_index("ix_treasury_check_transfers_organization_id", table_name="treasury_check_transfers")
    op.drop_table("treasury_check_transfers")
    op.drop_column("supplier_accounting_rules", "received_check_account_id")
