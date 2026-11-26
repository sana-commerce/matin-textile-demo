"""Persist active organization and branch on authenticated sessions."""
from alembic import op
import sqlalchemy as sa

revision = "0040_admin_session_context"
down_revision = "0039_activity_event_stream"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("user_sessions", sa.Column(
        "active_organization_id", sa.String(36),
        sa.ForeignKey("organizations.id", ondelete="SET NULL"), nullable=True,
    ))
    op.add_column("user_sessions", sa.Column(
        "active_branch_id", sa.String(36),
        sa.ForeignKey("branches.id", ondelete="SET NULL"), nullable=True,
    ))
    op.create_index(
        "ix_user_sessions_active_scope",
        "user_sessions",
        ["active_organization_id", "active_branch_id"],
    )


def downgrade():
    op.drop_index("ix_user_sessions_active_scope", table_name="user_sessions")
    op.drop_column("user_sessions", "active_branch_id")
    op.drop_column("user_sessions", "active_organization_id")
