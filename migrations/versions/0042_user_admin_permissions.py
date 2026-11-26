"""Register organization-scoped user administration permissions."""
from alembic import op
import sqlalchemy as sa

revision = "0042_user_admin_permissions"
down_revision = "0041_login_throttling"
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
        {"id": "sana-perm-users-view", "code": "users.view", "title": "View organization users"},
        {"id": "sana-perm-users-manage", "code": "users.manage", "title": "Manage organization users"},
    ])
    op.execute(sa.text("""
        INSERT INTO roles (id, code, title, is_system)
        VALUES
          ('sana-role-organization-manager', 'organization_manager', 'مدیر سازمان', TRUE),
          ('sana-role-branch-manager', 'branch_manager', 'مدیر شعبه', TRUE),
          ('sana-role-employee-basic', 'employee_basic', 'کارمند', TRUE)
        ON CONFLICT (code) DO NOTHING
    """))
    op.execute(sa.text("""
        INSERT INTO role_permissions (role_id, permission_id)
        SELECT r.id, p.id
        FROM roles r CROSS JOIN permissions p
        WHERE r.code IN ('organization_manager', 'branch_manager')
          AND p.code IN ('reports.view', 'events.view', 'users.view', 'users.manage')
        ON CONFLICT DO NOTHING
    """))
    op.execute(sa.text("""
        INSERT INTO role_permissions (role_id, permission_id)
        SELECT r.id, p.id
        FROM roles r CROSS JOIN permissions p
        WHERE r.code = 'organization_owner'
          AND p.code IN ('users.view', 'users.manage')
        ON CONFLICT DO NOTHING
    """))


def downgrade():
    op.execute(sa.text("""
        DELETE FROM roles
        WHERE code IN ('organization_manager', 'branch_manager', 'employee_basic')
          AND NOT EXISTS (
            SELECT 1 FROM memberships WHERE memberships.role_id = roles.id
          )
    """))
    op.execute(sa.text(
        "DELETE FROM role_permissions WHERE permission_id IN "
        "(SELECT id FROM permissions WHERE code IN ('users.view', 'users.manage'))"
    ))
    op.execute(sa.text(
        "DELETE FROM permissions WHERE code IN ('users.view', 'users.manage')"
    ))
