"""Persist immutable bank reconciliation snapshots."""
from alembic import op
import sqlalchemy as sa

revision = "0062_bank_recon_snapshot"
down_revision = "0061_bank_adj_perms"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "bank_reconciliation_snapshots",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("statement_id", sa.String(36), sa.ForeignKey("bank_statements.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("snapshot_version", sa.Integer(), nullable=False),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("currency", sa.String(12), nullable=False),
        sa.Column("reconciliation_status", sa.String(32), nullable=False),
        sa.Column("report_json", sa.JSON(), nullable=False),
        sa.Column("report_sha256", sa.String(64), nullable=False),
        sa.Column("finalized_by", sa.String(36), sa.ForeignKey("users.id", ondelete="RESTRICT")),
        sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("statement_id", "snapshot_version", name="uq_bank_recon_snapshot_version"),
        sa.CheckConstraint("snapshot_version > 0", name="ck_bank_recon_snapshot_positive_version"),
        sa.CheckConstraint(
            "reconciliation_status IN ('balanced', 'balanced_with_exceptions')",
            name="ck_bank_recon_snapshot_status",
        ),
    )
    op.create_index(
        "ix_bank_reconciliation_snapshots_organization_id",
        "bank_reconciliation_snapshots", ["organization_id"],
    )
    op.create_index(
        "ix_bank_reconciliation_snapshots_statement_id",
        "bank_reconciliation_snapshots", ["statement_id"],
    )
    op.execute("""
    CREATE OR REPLACE FUNCTION sana_prevent_bank_reconciliation_snapshot_mutation()
    RETURNS trigger AS $$
    BEGIN
        RAISE EXCEPTION 'Bank reconciliation snapshots are immutable';
    END;
    $$ LANGUAGE plpgsql;
    """)
    op.execute("""
    CREATE TRIGGER trg_bank_reconciliation_snapshots_immutable
    BEFORE UPDATE OR DELETE ON bank_reconciliation_snapshots
    FOR EACH ROW EXECUTE FUNCTION sana_prevent_bank_reconciliation_snapshot_mutation();
    """)


def downgrade():
    op.execute("DROP TRIGGER IF EXISTS trg_bank_reconciliation_snapshots_immutable ON bank_reconciliation_snapshots")
    op.execute("DROP FUNCTION IF EXISTS sana_prevent_bank_reconciliation_snapshot_mutation()")
    op.drop_index("ix_bank_reconciliation_snapshots_statement_id", table_name="bank_reconciliation_snapshots")
    op.drop_index("ix_bank_reconciliation_snapshots_organization_id", table_name="bank_reconciliation_snapshots")
    op.drop_table("bank_reconciliation_snapshots")
