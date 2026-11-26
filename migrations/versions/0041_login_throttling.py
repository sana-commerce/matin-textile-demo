"""Persist short-lived login failure counters for brute-force protection."""
from alembic import op
import sqlalchemy as sa

revision = "0041_login_throttling"
down_revision = "0040_admin_session_context"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "login_attempts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("identity_hash", sa.String(64), nullable=False),
        sa.Column("ip_address", sa.String(64), nullable=False),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_login_attempt_identity_time", "login_attempts",
        ["identity_hash", "ip_address", "attempted_at"],
    )
    op.create_index(
        "ix_login_attempt_ip_time", "login_attempts",
        ["ip_address", "attempted_at"],
    )


def downgrade():
    op.drop_index("ix_login_attempt_ip_time", table_name="login_attempts")
    op.drop_index("ix_login_attempt_identity_time", table_name="login_attempts")
    op.drop_table("login_attempts")
