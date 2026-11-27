"""Add third-party payment and allocation records."""
from alembic import op
import sqlalchemy as sa

revision = "0046_third_party_payments"
down_revision = "0045_third_party_obligations"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "third_party_accounting_rules",
        sa.Column("cash_account_id", sa.String(36), sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=True),
    )
    op.add_column(
        "third_party_accounting_rules",
        sa.Column("bank_account_id", sa.String(36), sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=True),
    )
    op.create_table(
        "third_party_payments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("payee_account_id", sa.String(36), sa.ForeignKey("third_party_payee_accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("payment_no", sa.String(100), nullable=False),
        sa.Column("payment_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(12), nullable=False),
        sa.Column("method", sa.String(24), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="posted"),
        sa.Column("accounting_journal_entry_id", sa.String(36), sa.ForeignKey("journal_entries.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("memo", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("organization_id", "payment_no", name="uq_third_party_payment_org_no"),
        sa.UniqueConstraint("accounting_journal_entry_id", name="uq_third_party_payment_journal"),
    )
    op.create_index("ix_third_party_payments_organization_id", "third_party_payments", ["organization_id"])
    op.create_index("ix_third_party_payments_payee_account_id", "third_party_payments", ["payee_account_id"])
    op.create_table(
        "third_party_payment_allocations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("payment_id", sa.String(36), sa.ForeignKey("third_party_payments.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("obligation_id", sa.String(36), sa.ForeignKey("third_party_obligations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.UniqueConstraint("payment_id", "obligation_id", name="uq_third_party_payment_obligation"),
    )
    op.create_index("ix_third_party_payment_allocations_payment_id", "third_party_payment_allocations", ["payment_id"])
    op.create_index("ix_third_party_payment_allocations_obligation_id", "third_party_payment_allocations", ["obligation_id"])


def downgrade():
    op.drop_index("ix_third_party_payment_allocations_obligation_id", table_name="third_party_payment_allocations")
    op.drop_index("ix_third_party_payment_allocations_payment_id", table_name="third_party_payment_allocations")
    op.drop_table("third_party_payment_allocations")
    op.drop_index("ix_third_party_payments_payee_account_id", table_name="third_party_payments")
    op.drop_index("ix_third_party_payments_organization_id", table_name="third_party_payments")
    op.drop_table("third_party_payments")
    op.drop_column("third_party_accounting_rules", "bank_account_id")
    op.drop_column("third_party_accounting_rules", "cash_account_id")
