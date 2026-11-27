"""Add controlled many-to-many bank reconciliation allocations."""
from alembic import op
import sqlalchemy as sa

revision = "0056_bank_match_allocations"
down_revision = "0055_account_parent_guard"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "bank_matches",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("bank_statement_line_id", sa.String(36),
                  sa.ForeignKey("bank_statement_lines.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("treasury_event_id", sa.String(36),
                  sa.ForeignKey("treasury_check_events.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("matched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("matched_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("reversed_at", sa.DateTime(timezone=True)),
        sa.Column("reversed_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("reversal_reason", sa.Text()),
        sa.CheckConstraint("amount_minor > 0", name="ck_bank_match_positive_amount"),
        sa.CheckConstraint("status IN ('active', 'reversed')", name="ck_bank_match_status"),
        sa.UniqueConstraint("bank_statement_line_id", "treasury_event_id", name="uq_bank_match_line_event"),
    )
    op.create_index("ix_bank_matches_bank_statement_line_id", "bank_matches", ["bank_statement_line_id"])
    op.create_index("ix_bank_matches_treasury_event_id", "bank_matches", ["treasury_event_id"])


def downgrade():
    op.drop_index("ix_bank_matches_treasury_event_id", table_name="bank_matches")
    op.drop_index("ix_bank_matches_bank_statement_line_id", table_name="bank_matches")
    op.drop_table("bank_matches")
