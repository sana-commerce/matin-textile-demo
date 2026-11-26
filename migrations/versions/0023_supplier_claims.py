"""Supplier claim tracking, evidence references and correspondence history."""
from alembic import op
import sqlalchemy as sa

revision = "0023_supplier_claims"
down_revision = "0022_credit_note_return_link"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "supplier_claims",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("supplier_account_id", sa.String(36), sa.ForeignKey("supplier_accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("purchase_order_id", sa.String(36), sa.ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("purchase_receipt_id", sa.String(36), sa.ForeignKey("purchase_receipts.id", ondelete="RESTRICT")),
        sa.Column("supplier_return_id", sa.String(36), sa.ForeignKey("supplier_returns.id", ondelete="RESTRICT")),
        sa.Column("supplier_bill_id", sa.String(36), sa.ForeignKey("supplier_bills.id", ondelete="RESTRICT")),
        sa.Column("supplier_credit_note_id", sa.String(36), sa.ForeignKey("supplier_credit_notes.id", ondelete="RESTRICT")),
        sa.Column("claim_no", sa.String(100), nullable=False),
        sa.Column("claim_type", sa.String(32), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="open"),
        sa.Column("reported_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("currency", sa.String(12), nullable=False),
        sa.Column("requested_amount_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("approved_amount_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("resolution", sa.Text()),
        sa.Column("follow_up_at", sa.DateTime(timezone=True)),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "supplier_account_id", "claim_no", name="uq_supplier_claim_no"),
        sa.UniqueConstraint("supplier_credit_note_id", name="uq_supplier_claim_credit_note"),
    )
    for column in ("organization_id", "supplier_account_id", "purchase_order_id", "purchase_receipt_id", "supplier_return_id", "supplier_bill_id"):
        op.create_index(f"ix_supplier_claims_{column}", "supplier_claims", [column])

    op.create_table(
        "supplier_claim_evidence",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("supplier_claim_id", sa.String(36), sa.ForeignKey("supplier_claims.id", ondelete="CASCADE"), nullable=False),
        sa.Column("evidence_type", sa.String(32), nullable=False),
        sa.Column("title", sa.String(240), nullable=False),
        sa.Column("storage_key", sa.String(500)),
        sa.Column("external_reference", sa.String(1000)),
        sa.Column("content_sha256", sa.String(64)),
        sa.Column("note", sa.Text()),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
    )
    op.create_index("ix_supplier_claim_evidence_supplier_claim_id", "supplier_claim_evidence", ["supplier_claim_id"])

    op.create_table(
        "supplier_claim_activities",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("supplier_claim_id", sa.String(36), sa.ForeignKey("supplier_claims.id", ondelete="CASCADE"), nullable=False),
        sa.Column("activity_type", sa.String(32), nullable=False),
        sa.Column("direction", sa.String(12)),
        sa.Column("channel", sa.String(24)),
        sa.Column("subject", sa.String(240)),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("next_follow_up_at", sa.DateTime(timezone=True)),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
    )
    op.create_index("ix_supplier_claim_activities_supplier_claim_id", "supplier_claim_activities", ["supplier_claim_id"])


def downgrade():
    op.drop_index("ix_supplier_claim_activities_supplier_claim_id", table_name="supplier_claim_activities")
    op.drop_table("supplier_claim_activities")
    op.drop_index("ix_supplier_claim_evidence_supplier_claim_id", table_name="supplier_claim_evidence")
    op.drop_table("supplier_claim_evidence")
    for column in ("organization_id", "supplier_account_id", "purchase_order_id", "purchase_receipt_id", "supplier_return_id", "supplier_bill_id"):
        op.drop_index(f"ix_supplier_claims_{column}", table_name="supplier_claims")
    op.drop_table("supplier_claims")
