"""Persist the bank statement reconciliation period start."""
from alembic import op
import sqlalchemy as sa

revision = "0060_bank_period"
down_revision = "0059_bank_adj"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "bank_statements",
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute("""
        UPDATE bank_statements AS statement
        SET period_start = COALESCE(
            (SELECT MIN(line.transaction_date)
             FROM bank_statement_lines AS line
             WHERE line.statement_id = statement.id),
            statement.statement_date
        )
    """)
    op.alter_column(
        "bank_statements", "period_start",
        existing_type=sa.DateTime(timezone=True), nullable=False,
    )


def downgrade():
    op.drop_column("bank_statements", "period_start")
