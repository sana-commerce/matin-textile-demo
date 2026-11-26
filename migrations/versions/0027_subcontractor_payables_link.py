"""Link subcontractor service invoices to production dispatches."""
from alembic import op
import sqlalchemy as sa

revision = "0027_subcontractor_ap"
down_revision = "0026_subcontractor_wip"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "supplier_bill_lines",
        sa.Column(
            "production_subcontractor_dispatch_id",
            sa.String(36),
            sa.ForeignKey("production_subcontractor_dispatches.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.create_unique_constraint(
        "uq_supplier_bill_line_subcontract_dispatch",
        "supplier_bill_lines",
        ["production_subcontractor_dispatch_id"],
    )


def downgrade():
    op.drop_constraint(
        "uq_supplier_bill_line_subcontract_dispatch",
        "supplier_bill_lines",
        type_="unique",
    )
    op.drop_column("supplier_bill_lines", "production_subcontractor_dispatch_id")
