"""Verify access-control permission definitions and owner bootstrap grants."""
from sqlalchemy import text

from sana_core.db import session_factory

REQUIRED = {
    "access.roles.assign",
    "access.roles.assign_system",
    "access.delegations.create",
    "access.delegations.approve",
    "access.delegations.manage",
    "access.audit.view",
}


def main():
    with session_factory()() as db:
        defined = set(db.execute(text(
            "SELECT code FROM permissions WHERE code LIKE 'access.%'"
        )).scalars().all())
        missing = REQUIRED - defined
        if missing:
            raise AssertionError(f"missing access permission definitions: {sorted(missing)}")

        owner_exists = db.execute(text(
            "SELECT 1 FROM roles WHERE code = 'organization_owner'"
        )).first()
        if owner_exists:
            granted = set(db.execute(text(
                "SELECT p.code FROM permissions p "
                "JOIN role_permissions rp ON rp.permission_id = p.id "
                "JOIN roles r ON r.id = rp.role_id "
                "WHERE r.code = 'organization_owner' AND p.code LIKE 'access.%'"
            )).scalars().all())
            missing_grants = REQUIRED - granted
            if missing_grants:
                raise AssertionError(
                    f"organization_owner missing access grants: {sorted(missing_grants)}"
                )

    print("PostgreSQL access-admin permission definitions and owner grants passed.")


if __name__ == "__main__":
    main()
