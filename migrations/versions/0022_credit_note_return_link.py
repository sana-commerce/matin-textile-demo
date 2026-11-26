"""Link supplier credit notes to physical return documents."""
from alembic import op
import sqlalchemy as sa

revision = "0022_credit_note_return_link"
down_revision = "0021_supplier_returns"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("supplier_credit_notes", sa.Column(
        "supplier_return_id", sa.String(36),
        sa.ForeignKey("supplier_returns.id", ondelete="RESTRICT"), nullable=True))
    op.create_unique_constraint(
        "uq_supplier_credit_note_return", "supplier_credit_notes", ["supplier_return_id"])


def downgrade():
    op.drop_constraint("uq_supplier_credit_note_return", "supplier_credit_notes", type_="unique")
    op.drop_column("supplier_credit_notes", "supplier_return_id")
