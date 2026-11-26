"""Add bank statement reconciliation tables."""
from alembic import op
import sqlalchemy as sa

revision = "0010_bank_reconciliation"
down_revision = "0009_treasury_accounting_rules"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "bank_statements",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("branch_id", sa.String(36), sa.ForeignKey("branches.id", ondelete="RESTRICT")),
        sa.Column("ledger_account_id", sa.String(36), sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("statement_reference", sa.String(100), nullable=False),
        sa.Column("statement_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("currency", sa.String(12), nullable=False),
        sa.Column("opening_balance_minor", sa.BigInteger(), nullable=False),
        sa.Column("closing_balance_minor", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("imported_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("reconciled_at", sa.DateTime(timezone=True)),
        sa.Column("reconciled_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("memo", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "ledger_account_id", "statement_reference", name="uq_bank_statement_account_reference"),
    )
    op.create_index("ix_bank_statements_organization_id", "bank_statements", ["organization_id"])
    op.create_table(
        "bank_statement_lines",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("statement_id", sa.String(36), sa.ForeignKey("bank_statements.id", ondelete="CASCADE"), nullable=False),
        sa.Column("line_number", sa.Integer(), nullable=False),
        sa.Column("transaction_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("value_date", sa.DateTime(timezone=True)),
        sa.Column("description", sa.String(500), nullable=False),
        sa.Column("bank_reference", sa.String(160)),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(12), nullable=False),
        sa.Column("matched_treasury_event_id", sa.String(36), sa.ForeignKey("treasury_check_events.id", ondelete="RESTRICT")),
        sa.Column("match_status", sa.String(20), nullable=False),
        sa.Column("matched_at", sa.DateTime(timezone=True)),
        sa.Column("matched_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("memo", sa.Text()),
        sa.UniqueConstraint("matched_treasury_event_id", name="uq_bank_statement_line_matched_event"),
        sa.UniqueConstraint("statement_id", "line_number", name="uq_bank_statement_line_number"),
    )
    op.create_index("ix_bank_statement_lines_statement_id", "bank_statement_lines", ["statement_id"])


def downgrade():
    op.drop_index("ix_bank_statement_lines_statement_id", table_name="bank_statement_lines")
    op.drop_table("bank_statement_lines")
    op.drop_index("ix_bank_statements_organization_id", table_name="bank_statements")
    op.drop_table("bank_statements")
