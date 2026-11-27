"""Allow bank matches to target posted general-ledger lines directly."""
from alembic import op
import sqlalchemy as sa

revision = "0058_bank_ledger_line_match"
down_revision = "0057_bank_statement_imports"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column(
        "bank_matches", "treasury_event_id",
        existing_type=sa.String(36), nullable=True,
    )
    op.add_column(
        "bank_matches",
        sa.Column(
            "journal_line_id", sa.String(36),
            sa.ForeignKey("journal_lines.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_bank_matches_journal_line_id", "bank_matches", ["journal_line_id"]
    )
    op.create_check_constraint(
        "ck_bank_match_has_target", "bank_matches",
        "treasury_event_id IS NOT NULL OR journal_line_id IS NOT NULL",
    )


def downgrade():
    op.execute("""
    DO $$
    BEGIN
        IF EXISTS (
            SELECT 1 FROM bank_matches
            WHERE treasury_event_id IS NULL
        ) THEN
            RAISE EXCEPTION
                'Cannot downgrade bank ledger-line matching while generic ledger matches exist';
        END IF;
    END;
    $$;
    """)
    op.drop_constraint("ck_bank_match_has_target", "bank_matches", type_="check")
    op.drop_index("ix_bank_matches_journal_line_id", table_name="bank_matches")
    op.drop_column("bank_matches", "journal_line_id")
    op.alter_column(
        "bank_matches", "treasury_event_id",
        existing_type=sa.String(36), nullable=False,
    )
