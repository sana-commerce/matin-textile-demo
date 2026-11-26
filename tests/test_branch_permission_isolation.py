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

def test_organization_wide_member_can_select_only_active_branch_in_same_org(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from unittest.mock import patch
    from sana_core.models import UserSession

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
        org_a = Organization(code="ORG-C", legal_name="Org C", display_name="Org C")
        org_b = Organization(code="ORG-D", legal_name="Org D", display_name="Org D")
        user = User(username="global-user", password_hash="not-a-real-hash")
        role = Role(code="global-role", title="Global role")
        db.add_all([org_a, org_b, user, role])
        db.flush()
        branch_a = Branch(organization=org_a, code="A", name="Branch A")
        branch_b = Branch(organization=org_b, code="B", name="Branch B")
        db.add_all([branch_a, branch_b])
        db.flush()
        db.add(Membership(user_id=user.id, organization_id=org_a.id, branch_id=None, role_id=role.id))
        raw_token = "test-session-token"
        db.add(UserSession(
            user_id=user.id, token_hash=security._digest(raw_token), csrf_hash="x" * 64,
            created_at=datetime.now(timezone.utc),
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        ))
        user_id, org_a_id, branch_a_id, branch_b_id = user.id, org_a.id, branch_a.id, branch_b.id

    monkeypatch.setattr(security, "session_scope", scope)
    with patch.object(security, "record_event"):
        assert security.set_session_context(raw_token, user_id, org_a_id, branch_a_id)
        assert not security.set_session_context(raw_token, user_id, org_a_id, branch_b_id)
    engine.dispose()
