"""Register role-scoped bank adjustment permissions."""
from alembic import op
import sqlalchemy as sa

revision = "0061_bank_adj_perms"
down_revision = "0060_bank_period"
branch_labels = None
depends_on = None

PERMISSIONS = [
    ("sana-perm-bank-adj-view", "bank_adjustment.view", "View bank adjustments"),
    ("sana-perm-bank-adj-request", "bank_adjustment.request", "Request bank adjustments"),
    ("sana-perm-bank-adj-approve", "bank_adjustment.approve", "Approve and post bank adjustments"),
    ("sana-perm-bank-adj-reject", "bank_adjustment.reject", "Reject bank adjustments"),
    ("sana-perm-bank-adj-reverse", "bank_adjustment.reverse", "Reverse posted bank adjustments"),
]


def upgrade():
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
          AND p.code IN (
            'bank_adjustment.view', 'bank_adjustment.request',
            'bank_adjustment.reject'
          )
        ON CONFLICT DO NOTHING
    """))


def downgrade():
    op.execute(sa.text("""
        DELETE FROM role_permissions
        WHERE permission_id IN (
            SELECT id FROM permissions
            WHERE code IN (
                'bank_adjustment.view', 'bank_adjustment.request',
                'bank_adjustment.approve', 'bank_adjustment.reject',
                'bank_adjustment.reverse'
            )
        )
    """))
    op.execute(sa.text("""
        DELETE FROM permissions
        WHERE code IN (
            'bank_adjustment.view', 'bank_adjustment.request',
            'bank_adjustment.approve', 'bank_adjustment.reject',
            'bank_adjustment.reverse'
        )
    """))
