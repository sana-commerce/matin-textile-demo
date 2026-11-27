"""Persist immutable bank statement imports with SHA-256 idempotency."""
from alembic import op
import sqlalchemy as sa

revision = "0057_bank_statement_imports"
down_revision = "0056_bank_match_allocations"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "bank_statement_imports",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36),
                  sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("ledger_account_id", sa.String(36),
                  sa.ForeignKey("ledger_accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("statement_id", sa.String(36),
                  sa.ForeignKey("bank_statements.id", ondelete="RESTRICT"), nullable=False, unique=True),
        sa.Column("source_filename", sa.String(255), nullable=False),
        sa.Column("file_format", sa.String(12), nullable=False),
        sa.Column("content_sha256", sa.String(64), nullable=False),
        sa.Column("content_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("raw_content", sa.LargeBinary(), nullable=False),
        sa.Column("parser_version", sa.String(32), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("import_status", sa.String(20), nullable=False, server_default="imported"),
        sa.Column("imported_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "organization_id", "ledger_account_id", "content_sha256",
            name="uq_bank_import_org_account_hash",
        ),
        sa.CheckConstraint("content_size_bytes > 0", name="ck_bank_import_positive_size"),
        sa.CheckConstraint("row_count > 0", name="ck_bank_import_positive_rows"),
        sa.CheckConstraint("file_format IN ('csv', 'xlsx')", name="ck_bank_import_format"),
    )
    op.create_index("ix_bank_statement_imports_organization_id", "bank_statement_imports", ["organization_id"])


def downgrade():
    op.drop_index("ix_bank_statement_imports_organization_id", table_name="bank_statement_imports")
    op.drop_table("bank_statement_imports")
