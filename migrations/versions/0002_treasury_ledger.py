"""Add general ledger and unallocated treasury checks."""
from alembic import op
import sqlalchemy as sa
revision = "0002_treasury_ledger"
down_revision = "0001_sana_foundation"
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("ledger_accounts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("code", sa.String(40), nullable=False), sa.Column("title", sa.String(180), nullable=False),
        sa.Column("account_type", sa.String(24), nullable=False),
        sa.Column("parent_id", sa.String(36), sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT")),
        sa.Column("currency", sa.String(12), nullable=False, server_default="IRR"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.UniqueConstraint("organization_id", "code", name="uq_ledger_account_org_code"))
    op.create_index("ix_ledger_accounts_organization_id", "ledger_accounts", ["organization_id"])
    op.create_table("journal_entries",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("branch_id", sa.String(36), sa.ForeignKey("branches.id", ondelete="RESTRICT")),
        sa.Column("entry_no", sa.String(60), nullable=False), sa.Column("entry_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("description", sa.Text(), nullable=False), sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
        sa.Column("source_type", sa.String(80)), sa.Column("source_id", sa.String(80)),
        sa.Column("posted_at", sa.DateTime(timezone=True)), sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.UniqueConstraint("organization_id", "entry_no", name="uq_journal_org_entry_no"))
    op.create_index("ix_journal_entries_organization_id", "journal_entries", ["organization_id"])
    op.create_table("journal_lines",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("journal_entry_id", sa.String(36), sa.ForeignKey("journal_entries.id", ondelete="CASCADE"), nullable=False),
        sa.Column("account_id", sa.String(36), sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("description", sa.String(300)), sa.Column("debit_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("credit_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("currency", sa.String(12), nullable=False, server_default="IRR"))
    op.create_index("ix_journal_lines_journal_entry_id", "journal_lines", ["journal_entry_id"])
    op.create_table("treasury_checks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("branch_id", sa.String(36), sa.ForeignKey("branches.id", ondelete="RESTRICT")),
        sa.Column("direction", sa.String(12), nullable=False), sa.Column("check_number", sa.String(80), nullable=False),
        sa.Column("bank_name", sa.String(120)), sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(12), nullable=False, server_default="IRR"),
        sa.Column("received_from_person_id", sa.String(36), sa.ForeignKey("people.id", ondelete="SET NULL")),
        sa.Column("issued_to_person_id", sa.String(36), sa.ForeignKey("people.id", ondelete="SET NULL")),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("due_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="in_custody"),
        sa.Column("memo", sa.Text()), sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_treasury_checks_organization_id", "treasury_checks", ["organization_id"])
    op.create_index("ix_treasury_check_org_status_due", "treasury_checks", ["organization_id", "status", "due_date"])
    op.create_table("treasury_check_allocations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("check_id", sa.String(36), sa.ForeignKey("treasury_checks.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("target_type", sa.String(40), nullable=False), sa.Column("target_id", sa.String(80), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False), sa.Column("allocated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("allocated_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")), sa.Column("memo", sa.Text()))
    op.create_index("ix_treasury_check_allocations_check_id", "treasury_check_allocations", ["check_id"])

def downgrade():
    op.drop_table("treasury_check_allocations")
    op.drop_table("treasury_checks")
    op.drop_table("journal_lines")
    op.drop_table("journal_entries")
    op.drop_table("ledger_accounts")
