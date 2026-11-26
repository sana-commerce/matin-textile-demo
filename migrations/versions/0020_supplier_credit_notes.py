"""Supplier credit notes reduce open accounts payable."""
from alembic import op
import sqlalchemy as sa

revision = "0020_supplier_credit_notes"
down_revision = "0019_supplier_check_settlement"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "supplier_credit_notes",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("supplier_account_id", sa.String(36), sa.ForeignKey("supplier_accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("supplier_bill_id", sa.String(36), sa.ForeignKey("supplier_bills.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("credit_note_no", sa.String(100), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("currency", sa.String(12), nullable=False),
        sa.Column("subtotal_minor", sa.BigInteger(), nullable=False),
        sa.Column("tax_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("total_minor", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="draft"),
        sa.Column("accounting_journal_entry_id", sa.String(36), sa.ForeignKey("journal_entries.id", ondelete="RESTRICT"), unique=True),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("memo", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "supplier_account_id", "credit_note_no", name="uq_supplier_credit_note_no"),
    )
    op.create_index("ix_supplier_credit_notes_organization_id", "supplier_credit_notes", ["organization_id"])
    op.create_index("ix_supplier_credit_notes_supplier_account_id", "supplier_credit_notes", ["supplier_account_id"])
    op.create_index("ix_supplier_credit_notes_supplier_bill_id", "supplier_credit_notes", ["supplier_bill_id"])


def downgrade():
    op.drop_index("ix_supplier_credit_notes_supplier_bill_id", table_name="supplier_credit_notes")
    op.drop_index("ix_supplier_credit_notes_supplier_account_id", table_name="supplier_credit_notes")
    op.drop_index("ix_supplier_credit_notes_organization_id", table_name="supplier_credit_notes")
    op.drop_table("supplier_credit_notes")
