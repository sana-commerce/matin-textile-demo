from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from sana_core import security
from sana_core.models import (
    Base, Branch, Membership, Organization, Permission, Role, RolePermission, User,
)


def test_branch_only_permission_never_leaks_to_all_branches_scope(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    @contextmanager
    def scope():
        db = factory()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    with scope() as db:
        org = Organization(code="ORG-A", legal_name="Org A", display_name="Org A")
        other_org = Organization(code="ORG-B", legal_name="Org B", display_name="Org B")
        user = User(username="branch-user", password_hash="not-a-real-hash")
        branch_a = Branch(organization=org, code="A", name="Branch A")
        branch_b = Branch(organization=org, code="B", name="Branch B")
        role_branch = Role(code="branch-report", title="Branch report")
        role_global = Role(code="global-basic", title="Global basic")
        permission = Permission(code="reports.view", title="View reports")
        db.add_all([org, other_org, user, branch_a, branch_b, role_branch, role_global, permission])
        db.flush()
        db.add_all([
            RolePermission(role_id=role_branch.id, permission_id=permission.id),
            Membership(user_id=user.id, organization_id=org.id, branch_id=branch_a.id, role_id=role_branch.id),
            Membership(user_id=user.id, organization_id=org.id, branch_id=None, role_id=role_global.id),
        ])
        db.flush()
        user_id, org_id, branch_a_id, branch_b_id = user.id, org.id, branch_a.id, branch_b.id

    monkeypatch.setattr(security, "session_scope", scope)
    try:
        assert not security.has_permission(user_id, org_id, "reports.view", None)
        assert security.has_permission(user_id, org_id, "reports.view", branch_a_id)
        assert not security.has_permission(user_id, org_id, "reports.view", branch_b_id)
    finally:
        engine.dispose()
