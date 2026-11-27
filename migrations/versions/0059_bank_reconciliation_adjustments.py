"""Add dual-control bank reconciliation adjustments."""
from alembic import op
import sqlalchemy as sa

revision = "0059_bank_reconciliation_adjustments"
down_revision = "0058_bank_ledger_line_match"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "bank_reconciliation_adjustments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("statement_id", sa.String(36), sa.ForeignKey("bank_statements.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("statement_line_id", sa.String(36), sa.ForeignKey("bank_statement_lines.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("offset_account_id", sa.String(36), sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("bank_effect", sa.String(12), nullable=False),
        sa.Column("reason_code", sa.String(32), nullable=False),
        sa.Column("description", sa.String(300), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("requested_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("approved_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("journal_entry_id", sa.String(36), sa.ForeignKey("journal_entries.id", ondelete="RESTRICT"), unique=True),
        sa.Column("reversal_journal_entry_id", sa.String(36), sa.ForeignKey("journal_entries.id", ondelete="RESTRICT"), unique=True),
        sa.Column("reversed_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("reversed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("amount_minor > 0", name="ck_bank_adjustment_positive_amount"),
        sa.CheckConstraint("bank_effect IN ('increase', 'decrease')", name="ck_bank_adjustment_effect"),
        sa.CheckConstraint("status IN ('pending', 'posted', 'reversed', 'rejected')", name="ck_bank_adjustment_status"),
    )
    op.create_index("ix_bank_reconciliation_adjustments_organization_id", "bank_reconciliation_adjustments", ["organization_id"])
    op.create_index("ix_bank_reconciliation_adjustments_statement_id", "bank_reconciliation_adjustments", ["statement_id"])


def downgrade():
    op.drop_index("ix_bank_reconciliation_adjustments_statement_id", table_name="bank_reconciliation_adjustments")
    op.drop_index("ix_bank_reconciliation_adjustments_organization_id", table_name="bank_reconciliation_adjustments")
    op.drop_table("bank_reconciliation_adjustments")
