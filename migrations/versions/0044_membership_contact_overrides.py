"""Add organization-scoped membership contact overrides."""
from alembic import op
import sqlalchemy as sa

revision = "0044_membership_contact_overrides"
down_revision = "0043_user_password_recovery"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("memberships", sa.Column("display_name_override", sa.String(240), nullable=True))
    op.add_column("memberships", sa.Column("phone_override", sa.String(40), nullable=True))
    op.add_column("memberships", sa.Column("email_override", sa.String(254), nullable=True))


def downgrade():
    op.drop_column("memberships", "email_override")
    op.drop_column("memberships", "phone_override")
    op.drop_column("memberships", "display_name_override")
