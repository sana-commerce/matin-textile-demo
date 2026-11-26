"""Link supplier payment instructions to outgoing treasury checks."""
from alembic import op
import sqlalchemy as sa

revision = "0019_supplier_check_settlement"
down_revision = "0018_supplier_payables"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("supplier_payments", sa.Column(
        "treasury_check_id", sa.String(36),
        sa.ForeignKey("treasury_checks.id", ondelete="RESTRICT"), nullable=True))
    op.create_unique_constraint(
        "uq_supplier_payment_treasury_check", "supplier_payments", ["treasury_check_id"])


def downgrade():
    op.drop_constraint("uq_supplier_payment_treasury_check", "supplier_payments", type_="unique")
    op.drop_column("supplier_payments", "treasury_check_id")
