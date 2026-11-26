from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from sana_core import events, security, user_admin, user_security
from sana_core.models import (
    Base, Membership, Organization, Permission, Role, RolePermission, User, UserSession,
)
from sana_core.security import hash_password, verify_password
from sana_core.user_security import (
    PasswordRecoveryError, PasswordResetToken, UserSecurityState,
    consume_password_reset, issue_password_reset, requires_password_change,
)


def _database(monkeypatch):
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

    monkeypatch.setattr(security, "settings", lambda: SimpleNamespace(password_iterations=1000))
    for module in (events, security, user_admin, user_security):
        monkeypatch.setattr(module, "session_scope", scope)
    monkeypatch.setattr(events, "record_event", lambda **kwargs: "event-id")
    monkeypatch.setattr(user_admin, "record_event", lambda **kwargs: "event-id")
    monkeypatch.setattr(user_security, "record_event", lambda **kwargs: "event-id")
    return engine, scope


def _identity(scope):
    with scope() as db:
        org_a = Organization(code="ORG-A", legal_name="A", display_name="Business A")
        org_b = Organization(code="ORG-B", legal_name="B", display_name="Business B")
        manager_role = Role(code="manager-test", title="Manager")
        owner_role = Role(code="organization_owner", title="Owner")
        staff_role = Role(code="staff-test", title="Staff")
        manage = Permission(code="users.manage", title="Manage users")
        db.add_all([org_a, org_b, manager_role, owner_role, staff_role, manage])
        db.flush()
        db.add(RolePermission(role_id=manager_role.id, permission_id=manage.id))
        manager = User(username="manager", password_hash=hash_password("manager-password-123"))
        owner = User(username="owner", password_hash=hash_password("owner-password-123"))
        shared = User(username="shared-user", password_hash=hash_password("shared-password-123"))
        db.add_all([manager, owner, shared])
        db.flush()
        owner_a = Membership(user_id=owner.id, organization_id=org_a.id, role_id=owner_role.id)
        manager_a = Membership(user_id=manager.id, organization_id=org_a.id, role_id=manager_role.id)
        shared_a = Membership(user_id=shared.id, organization_id=org_a.id, role_id=staff_role.id)
        shared_b = Membership(user_id=shared.id, organization_id=org_b.id, role_id=staff_role.id)
        db.add_all([owner_a, manager_a, shared_a, shared_b])
        db.flush()
        return {
            "org_a": org_a.id, "org_b": org_b.id, "manager": manager.id,
            "owner": owner.id, "shared": shared.id, "owner_membership": owner_a.id,
            "shared_a": shared_a.id, "shared_b": shared_b.id,
            "staff_role": staff_role.id,
        }


def test_shared_user_membership_deactivation_is_scoped_to_one_business(monkeypatch):
    engine, scope = _database(monkeypatch)
    ids = _identity(scope)
    user_admin.update_membership(
        actor_id=ids["manager"], organization_id=ids["org_a"], branch_id=None,
        membership_id=ids["shared_a"], is_active=False,
    )
    with scope() as db:
        a = db.get(Membership, ids["shared_a"])
        b = db.get(Membership, ids["shared_b"])
        assert a.is_active is False
        assert b.is_active is True
        assert db.scalar(select(Membership.id).where(
            Membership.user_id == ids["shared"],
            Membership.organization_id == ids["org_b"],
            Membership.is_active.is_(True),
        )) == ids["shared_b"]
    engine.dispose()


def test_last_active_owner_cannot_be_deactivated(monkeypatch):
    engine, scope = _database(monkeypatch)
    ids = _identity(scope)
    with pytest.raises(user_admin.UserAdminError, match="دست‌کم یک مالک فعال"):
        user_admin.update_membership(
            actor_id=ids["manager"], organization_id=ids["org_a"], branch_id=None,
            membership_id=ids["owner_membership"], is_active=False,
        )
    with scope() as db:
        assert db.get(Membership, ids["owner_membership"]).is_active is True
    engine.dispose()


def test_owner_can_be_deactivated_when_another_active_owner_exists(monkeypatch):
    engine, scope = _database(monkeypatch)
    ids = _identity(scope)
    with scope() as db:
        second = User(username="owner-2", password_hash=hash_password("owner2-password-123"))
        db.add(second)
        db.flush()
        role = db.scalar(select(Role).where(Role.code == "organization_owner"))
        db.add(Membership(user_id=second.id, organization_id=ids["org_a"], role_id=role.id))
    user_admin.update_membership(
        actor_id=ids["manager"], organization_id=ids["org_a"], branch_id=None,
        membership_id=ids["owner_membership"], is_active=False,
    )
    with scope() as db:
        assert db.get(Membership, ids["owner_membership"]).is_active is False
    engine.dispose()


def test_password_reset_is_hashed_single_use_and_revokes_sessions(monkeypatch):
    engine, scope = _database(monkeypatch)
    ids = _identity(scope)
    with scope() as db:
        db.add(UserSession(
            user_id=ids["shared"], token_hash="a" * 64, csrf_hash="b" * 64,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        ))
    token = issue_password_reset(
        actor_id=ids["manager"], organization_id=ids["org_a"],
        target_user_id=ids["shared"],
    )
    with scope() as db:
        saved = db.scalar(select(PasswordResetToken).where(PasswordResetToken.user_id == ids["shared"]))
        assert saved.token_hash != token
        assert saved.used_at is None
    consume_password_reset(token=token, new_password="a-new-secure-password-123")
    with scope() as db:
        user = db.get(User, ids["shared"])
        session = db.scalar(select(UserSession).where(UserSession.user_id == ids["shared"]))
        assert verify_password("a-new-secure-password-123", user.password_hash)
        assert session.revoked_at is not None
    with pytest.raises(PasswordRecoveryError):
        consume_password_reset(token=token, new_password="another-new-password-123")
    engine.dispose()


def test_new_user_security_state_requires_first_login_password_change(monkeypatch):
    engine, scope = _database(monkeypatch)
    ids = _identity(scope)
    with scope() as db:
        db.add(UserSecurityState(user_id=ids["shared"], must_change_password=True))
    assert requires_password_change(ids["shared"]) is True
    engine.dispose()
