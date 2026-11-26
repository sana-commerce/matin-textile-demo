"""Add configurable accounting rules for treasury check events."""
from alembic import op
import sqlalchemy as sa

revision = "0009_treasury_accounting_rules"
down_revision = "0008_check_issue_timestamps"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "treasury_check_events",
        sa.Column(
            "accounting_journal_entry_id",
            sa.String(36),
            sa.ForeignKey("journal_entries.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.create_unique_constraint(
        "uq_treasury_check_event_journal",
        "treasury_check_events",
        ["accounting_journal_entry_id"],
    )
    op.create_table(
        "treasury_accounting_rules",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "organization_id", sa.String(36),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("event_code", sa.String(60), nullable=False),
        sa.Column(
            "debit_account_id", sa.String(36),
            sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "credit_account_id", sa.String(36),
            sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.UniqueConstraint(
            "organization_id", "event_code", name="uq_treasury_rule_org_event"
        ),
    )
    op.create_index(
        "ix_treasury_accounting_rules_organization_id",
        "treasury_accounting_rules", ["organization_id"],
    )


def downgrade():
    op.drop_index(
        "ix_treasury_accounting_rules_organization_id",
        table_name="treasury_accounting_rules",
    )
    op.drop_table("treasury_accounting_rules")
    op.drop_constraint(
        "uq_treasury_check_event_journal", "treasury_check_events", type_="unique"
    )
    op.drop_column("treasury_check_events", "accounting_journal_entry_id")
