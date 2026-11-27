"""Seed canonical access-control permissions for the organization owner role."""
from uuid import uuid4

from alembic import op
import sqlalchemy as sa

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
    bind = op.get_bind()
    owner_id = bind.execute(
        sa.text("SELECT id FROM roles WHERE code = :code"),
        {"code": "organization_owner"},
    ).scalar_one_or_none()

    for code, title in ACCESS_PERMISSIONS:
        permission_id = bind.execute(
            sa.text("SELECT id FROM permissions WHERE code = :code"),
            {"code": code},
        ).scalar_one_or_none()
        if permission_id is None:
            permission_id = str(uuid4())
            bind.execute(
                sa.text(
                    "INSERT INTO permissions (id, code, title) "
                    "VALUES (:id, :code, :title)"
                ),
                {"id": permission_id, "code": code, "title": title},
            )
        if owner_id:
            exists = bind.execute(
                sa.text(
                    "SELECT 1 FROM role_permissions "
                    "WHERE role_id = :role_id AND permission_id = :permission_id"
                ),
                {"role_id": owner_id, "permission_id": permission_id},
            ).first()
            if not exists:
                bind.execute(
                    sa.text(
                        "INSERT INTO role_permissions (role_id, permission_id) "
                        "VALUES (:role_id, :permission_id)"
                    ),
                    {"role_id": owner_id, "permission_id": permission_id},
                )


def downgrade():
    bind = op.get_bind()
    codes = [code for code, _ in ACCESS_PERMISSIONS]
    permission_ids = bind.execute(
        sa.text("SELECT id FROM permissions WHERE code = ANY(:codes)"),
        {"codes": codes},
    ).scalars().all()
    if permission_ids:
        bind.execute(
            sa.text(
                "DELETE FROM role_permissions rp USING roles r "
                "WHERE rp.role_id = r.id AND r.code = 'organization_owner' "
                "AND rp.permission_id = ANY(:ids)"
            ),
            {"ids": permission_ids},
        )
        # Keep permission definitions if policy/delegation history references them.
        bind.execute(
            sa.text(
                "DELETE FROM permissions p WHERE p.code = ANY(:codes) "
                "AND NOT EXISTS (SELECT 1 FROM role_permissions rp "
                "WHERE rp.permission_id = p.id) "
                "AND NOT EXISTS (SELECT 1 FROM delegation_permissions d "
                "WHERE d.permission_id = p.id) "
                "AND NOT EXISTS (SELECT 1 FROM access_policy_rules r "
                "WHERE r.permission_id = p.id)"
            ),
            {"codes": codes},
        )
