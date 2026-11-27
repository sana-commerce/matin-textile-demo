"""Seed canonical access-control permissions for the organization owner role."""
from uuid import NAMESPACE_URL, uuid5

from alembic import op

revision = "0069_access_admin_permissions"
down_revision = "0068_delegation_scope"
branch_labels = None
depends_on = None

ACCESS_PERMISSIONS = (
    ("access.roles.assign", "واگذاری نقش"),
    ("access.roles.assign_system", "واگذاری نقش سیستمی"),
    ("access.delegations.create", "ایجاد تفویض اختیار"),
    ("access.delegations.approve", "تأیید تفویض اختیار"),
    ("access.delegations.manage", "مدیریت و لغو تفویض اختیار"),
    ("access.audit.view", "مشاهده ممیزی دسترسی"),
)


def upgrade():
    # Deterministic IDs and idempotent INSERT..SELECT statements support both
    # online PostgreSQL execution and Alembic's offline SQL generation.
    for code, title in ACCESS_PERMISSIONS:
        permission_id = str(uuid5(NAMESPACE_URL, "sana.permission." + code))
        op.execute(
            "INSERT INTO permissions (id, code, title) "
            f"SELECT '{permission_id}', '{code}', '{title}' "
            f"WHERE NOT EXISTS (SELECT 1 FROM permissions WHERE code = '{code}')"
        )
        op.execute(
            "INSERT INTO role_permissions (role_id, permission_id) "
            "SELECT r.id, p.id FROM roles r CROSS JOIN permissions p "
            "WHERE r.code = 'organization_owner' "
            f"AND p.code = '{code}' "
            "AND NOT EXISTS (SELECT 1 FROM role_permissions rp "
            "WHERE rp.role_id = r.id AND rp.permission_id = p.id)"
        )


def downgrade():
    for code, _title in ACCESS_PERMISSIONS:
        op.execute(
            "DELETE FROM role_permissions rp USING roles r, permissions p "
            "WHERE rp.role_id = r.id AND rp.permission_id = p.id "
            f"AND r.code = 'organization_owner' AND p.code = '{code}'"
        )
        op.execute(
            "DELETE FROM permissions p "
            f"WHERE p.code = '{code}' "
            "AND NOT EXISTS (SELECT 1 FROM role_permissions rp WHERE rp.permission_id = p.id) "
            "AND NOT EXISTS (SELECT 1 FROM delegation_permissions d WHERE d.permission_id = p.id) "
            "AND NOT EXISTS (SELECT 1 FROM access_policy_rules a WHERE a.permission_id = p.id)"
        )
