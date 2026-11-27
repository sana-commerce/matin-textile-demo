"""Add standalone third-party obligation documents and accounting rules."""
from alembic import op
import sqlalchemy as sa

revision = "0045_third_party_obligations"
down_revision = "0044_membership_contacts"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "third_party_accounting_rules",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("currency", sa.String(12), nullable=False),
        sa.Column("accounts_payable_account_id", sa.String(36), sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("expense_account_id", sa.String(36), sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("organization_id", "currency", name="uq_third_party_rule_org_currency"),
    )
    op.create_index("ix_third_party_accounting_rules_organization_id", "third_party_accounting_rules", ["organization_id"])

    op.create_table(
        "third_party_payee_accounts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("person_id", sa.String(36), sa.ForeignKey("people.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("account_code", sa.String(60), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("memo", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("organization_id", "account_code", name="uq_third_party_payee_org_code"),
        sa.UniqueConstraint("organization_id", "person_id", name="uq_third_party_payee_org_person"),
    )
    op.create_index("ix_third_party_payee_accounts_organization_id", "third_party_payee_accounts", ["organization_id"])

    op.create_table(
        "third_party_obligations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("payee_account_id", sa.String(36), sa.ForeignKey("third_party_payee_accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("obligation_no", sa.String(100), nullable=False),
        sa.Column("description", sa.String(500), nullable=False),
        sa.Column("source_type", sa.String(80), nullable=True),
        sa.Column("source_id", sa.String(80), nullable=True),
        sa.Column("issue_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("due_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("currency", sa.String(12), nullable=False),
        sa.Column("total_minor", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="draft"),
        sa.Column("accounting_journal_entry_id", sa.String(36), sa.ForeignKey("journal_entries.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("memo", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("organization_id", "obligation_no", name="uq_third_party_obligation_org_no"),
        sa.UniqueConstraint("accounting_journal_entry_id", name="uq_third_party_obligation_journal"),
    )
    op.create_index("ix_third_party_obligations_organization_id", "third_party_obligations", ["organization_id"])
    op.create_index("ix_third_party_obligations_payee_account_id", "third_party_obligations", ["payee_account_id"])
    op.create_index(
        "ix_third_party_obligation_org_status_due",
        "third_party_obligations", ["organization_id", "status", "due_date"],
    )


def downgrade():
    op.drop_index("ix_third_party_obligation_org_status_due", table_name="third_party_obligations")
    op.drop_index("ix_third_party_obligations_payee_account_id", table_name="third_party_obligations")
    op.drop_index("ix_third_party_obligations_organization_id", table_name="third_party_obligations")
    op.drop_table("third_party_obligations")
    op.drop_index("ix_third_party_payee_accounts_organization_id", table_name="third_party_payee_accounts")
    op.drop_table("third_party_payee_accounts")
    op.drop_index("ix_third_party_accounting_rules_organization_id", table_name="third_party_accounting_rules")
    op.drop_table("third_party_accounting_rules")
