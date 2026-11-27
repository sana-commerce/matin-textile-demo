"""Link third-party payment reservations to outgoing treasury checks."""
from alembic import op
import sqlalchemy as sa

revision = "0047_third_party_check_payments"
down_revision = "0046_third_party_payments"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "third_party_payments",
        sa.Column("treasury_check_id", sa.String(36), sa.ForeignKey("treasury_checks.id", ondelete="RESTRICT"), nullable=True),
    )
    op.create_unique_constraint(
        "uq_third_party_payment_treasury_check",
        "third_party_payments",
        ["treasury_check_id"],
    )


def downgrade():
    op.drop_constraint(
        "uq_third_party_payment_treasury_check",
        "third_party_payments",
        type_="unique",
    )
    op.drop_column("third_party_payments", "treasury_check_id")
