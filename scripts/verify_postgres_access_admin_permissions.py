"""Verify access administration permissions are seeded for organization owners."""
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
        rows = set(db.execute(text(
            "SELECT p.code FROM permissions p "
            "JOIN role_permissions rp ON rp.permission_id = p.id "
            "JOIN roles r ON r.id = rp.role_id "
            "WHERE r.code = 'organization_owner' AND p.code LIKE 'access.%'"
        )).scalars().all())
    missing = REQUIRED - rows
    if missing:
        raise AssertionError(f"organization_owner missing access permissions: {sorted(missing)}")
    print("PostgreSQL access-admin permission seed: all owner permissions present.")


if __name__ == "__main__":
    main()
