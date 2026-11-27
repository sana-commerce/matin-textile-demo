"""Enforce basic double-entry journal-line invariants in the database."""
from alembic import op
import sqlalchemy as sa

revision = "0048_journal_line_integrity"
down_revision = "0047_third_party_check_payments"
branch_labels = None
depends_on = None


def upgrade():
    op.create_check_constraint(
        "ck_journal_line_debit_nonnegative",
        "journal_lines",
        "debit_minor >= 0",
    )
    op.create_check_constraint(
        "ck_journal_line_credit_nonnegative",
        "journal_lines",
        "credit_minor >= 0",
    )
    op.create_check_constraint(
        "ck_journal_line_single_sided",
        "journal_lines",
        "NOT (debit_minor > 0 AND credit_minor > 0)",
    )
    op.create_check_constraint(
        "ck_journal_line_nonzero",
        "journal_lines",
        "debit_minor > 0 OR credit_minor > 0",
    )


def downgrade():
    op.drop_constraint("ck_journal_line_nonzero", "journal_lines", type_="check")
    op.drop_constraint("ck_journal_line_single_sided", "journal_lines", type_="check")
    op.drop_constraint("ck_journal_line_credit_nonnegative", "journal_lines", type_="check")
    op.drop_constraint("ck_journal_line_debit_nonnegative", "journal_lines", type_="check")
