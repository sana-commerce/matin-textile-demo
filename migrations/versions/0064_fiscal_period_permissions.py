"""Register role-scoped fiscal period, close and reopen permissions."""
from alembic import op
import sqlalchemy as sa

revision = "0064_fiscal_period_permissions"
down_revision = "0063_fiscal_periods"
branch_labels = None
depends_on = None

PERMISSIONS = [
    ("sana-perm-fiscal-view", "fiscal_period.view", "View fiscal calendars and periods"),
    ("sana-perm-fiscal-create", "fiscal_period.create", "Create fiscal calendars and periods"),
    ("sana-perm-fiscal-soft-close", "fiscal_period.soft_close", "Soft-close a fiscal period"),
    ("sana-perm-fiscal-close-request", "fiscal_period.close.request", "Request fiscal period close"),
    ("sana-perm-fiscal-close-approve", "fiscal_period.close.approve", "Approve fiscal period close"),
    ("sana-perm-fiscal-reopen-request", "fiscal_period.reopen.request", "Request fiscal period reopen"),
    ("sana-perm-fiscal-reopen-approve", "fiscal_period.reopen.approve", "Approve fiscal period reopen"),
    ("sana-perm-fiscal-snapshot-view", "fiscal_period.snapshot.view", "View immutable fiscal close snapshots"),
]


def upgrade():
    op.execute(sa.text("""
        INSERT INTO roles (id, code, title, is_system)
        VALUES
          ('sana-role-org-manager', 'organization_manager', 'مدیر کسب‌وکار', TRUE),
          ('sana-role-branch-manager', 'branch_manager', 'مدیر شعبه', TRUE)
        ON CONFLICT (code) DO NOTHING
    """))
    permissions = sa.table(
        "permissions",
        sa.column("id", sa.String(36)),
        sa.column("code", sa.String(120)),
        sa.column("title", sa.String(180)),
    )
    op.bulk_insert(permissions, [
        {"id": permission_id, "code": code, "title": title}
        for permission_id, code, title in PERMISSIONS
    ])
    op.execute(sa.text("""
        INSERT INTO role_permissions (role_id, permission_id)
        SELECT r.id, p.id
        FROM roles r CROSS JOIN permissions p
        WHERE r.code IN ('organization_owner', 'organization_manager')
          AND p.code IN (
            'fiscal_period.view', 'fiscal_period.create', 'fiscal_period.soft_close',
            'fiscal_period.close.request', 'fiscal_period.close.approve',
            'fiscal_period.reopen.request', 'fiscal_period.snapshot.view'
          )
        ON CONFLICT DO NOTHING
    """))
    op.execute(sa.text("""
        INSERT INTO role_permissions (role_id, permission_id)
        SELECT r.id, p.id
        FROM roles r CROSS JOIN permissions p
        WHERE r.code = 'organization_owner'
          AND p.code = 'fiscal_period.reopen.approve'
        ON CONFLICT DO NOTHING
    """))
    op.execute(sa.text("""
        INSERT INTO role_permissions (role_id, permission_id)
        SELECT r.id, p.id
        FROM roles r CROSS JOIN permissions p
        WHERE r.code = 'organization_manager'
          AND p.code IN (
            'bank_adjustment.view', 'bank_adjustment.request',
            'bank_adjustment.approve', 'bank_adjustment.reject',
            'bank_adjustment.reverse'
          )
        ON CONFLICT DO NOTHING
    """))
    op.execute(sa.text("""
        INSERT INTO role_permissions (role_id, permission_id)
        SELECT r.id, p.id
        FROM roles r CROSS JOIN permissions p
        WHERE r.code = 'branch_manager'
          AND p.code = 'fiscal_period.view'
        ON CONFLICT DO NOTHING
    """))


def downgrade():
    op.execute(sa.text("""
        DELETE FROM role_permissions
        WHERE permission_id IN (
            SELECT id FROM permissions WHERE code IN (
                'fiscal_period.view', 'fiscal_period.create', 'fiscal_period.soft_close',
                'fiscal_period.close.request', 'fiscal_period.close.approve',
                'fiscal_period.reopen.request', 'fiscal_period.reopen.approve',
                'fiscal_period.snapshot.view'
            )
        )
    """))
    op.execute(sa.text("""
        DELETE FROM permissions
        WHERE code IN (
            'fiscal_period.view', 'fiscal_period.create', 'fiscal_period.soft_close',
            'fiscal_period.close.request', 'fiscal_period.close.approve',
            'fiscal_period.reopen.request', 'fiscal_period.reopen.approve',
            'fiscal_period.snapshot.view'
        )
    """))
