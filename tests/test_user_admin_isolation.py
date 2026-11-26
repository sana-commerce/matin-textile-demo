from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from sana_core import security, user_admin
from sana_core.models import (
    Base, Branch, Membership, Organization, Permission, Role, RolePermission, User,
)


def test_user_listing_is_isolated_by_organization_and_branch(monkeypatch):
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
        org_a = Organization(code="SCOPE-A", legal_name="A", display_name="Business A")
        org_b = Organization(code="SCOPE-B", legal_name="B", display_name="Business B")
        db.add_all([org_a, org_b])
        db.flush()
        a1 = Branch(organization_id=org_a.id, code="A1", name="A branch 1")
        a2 = Branch(organization_id=org_a.id, code="A2", name="A branch 2")
        b1 = Branch(organization_id=org_b.id, code="B1", name="B branch 1")
        actor = User(username="scope-admin", password_hash="unused")
        in_a1 = User(username="a1-user", password_hash="unused")
        in_a2 = User(username="a2-user", password_hash="unused")
        in_b = User(username="b-user", password_hash="unused")
        admin_role = Role(code="scope-admin-role", title="Admin")
        staff_role = Role(code="scope-staff-role", title="Staff")
        view_users = Permission(code="users.view", title="View users")
        db.add_all([a1, a2, b1, actor, in_a1, in_a2, in_b, admin_role, staff_role, view_users])
        db.flush()
        db.add_all([
            RolePermission(role_id=admin_role.id, permission_id=view_users.id),
            Membership(user_id=actor.id, organization_id=org_a.id, branch_id=None, role_id=admin_role.id),
            Membership(user_id=in_a1.id, organization_id=org_a.id, branch_id=a1.id, role_id=staff_role.id),
            Membership(user_id=in_a2.id, organization_id=org_a.id, branch_id=a2.id, role_id=staff_role.id),
            Membership(user_id=in_b.id, organization_id=org_b.id, branch_id=b1.id, role_id=staff_role.id),
        ])
        actor_id, org_a_id, a1_id = actor.id, org_a.id, a1.id

    monkeypatch.setattr(security, "session_scope", scope)
    monkeypatch.setattr(user_admin, "session_scope", scope)

    all_org_users = user_admin.list_users(
        actor_id=actor_id, organization_id=org_a_id, branch_id=None
    )
    assert {row["username"] for row in all_org_users} == {
        "scope-admin", "a1-user", "a2-user"
    }

    branch_users = user_admin.list_users(
        actor_id=actor_id, organization_id=org_a_id, branch_id=a1_id
    )
    assert {row["username"] for row in branch_users} == {
        "scope-admin", "a1-user"
    }
    engine.dispose()
