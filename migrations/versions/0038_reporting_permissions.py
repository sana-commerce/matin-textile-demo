"""Register management reporting permissions for role-based access control."""
from alembic import op
import sqlalchemy as sa

revision = "0038_reporting_permissions"
down_revision = "0037_recovered_scrap_exits"
branch_labels = None
depends_on = None


def upgrade():
    permissions = sa.table(
        "permissions",
        sa.column("id", sa.String(36)),
        sa.column("code", sa.String(120)),
        sa.column("title", sa.String(180)),
    )
    op.bulk_insert(permissions, [
        {"id": "sana-perm-reports-view", "code": "reports.view", "title": "View management reports"},
        {"id": "sana-perm-reports-export", "code": "reports.export", "title": "Export management reports"},
    ])


def downgrade():
    op.execute(sa.text(
        "DELETE FROM role_permissions WHERE permission_id IN "
        "(SELECT id FROM permissions WHERE code IN ('reports.view', 'reports.export'))"
    ))
    op.execute(sa.text(
        "DELETE FROM permissions WHERE code IN ('reports.view', 'reports.export')"
    ))
