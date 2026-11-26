from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from sana_core import events, security, user_admin, user_security
from sana_core.models import (
    Base, Branch, Membership, Organization, Permission, Role, RolePermission, User, UserSession,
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
        db.add_all([
            RolePermission(role_id=manager_role.id, permission_id=manage.id),
            RolePermission(role_id=owner_role.id, permission_id=manage.id),
        ])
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
    with scope() as db:
        branch = Branch(organization_id=ids["org_a"], code="A-SEC", name="A security branch")
        db.add(branch)
        db.flush()
        db.get(Membership, ids["shared_a"]).branch_id = branch.id
        branch_id = branch.id
        db.add_all([
            UserSession(user_id=ids["shared"], token_hash="c" * 64, csrf_hash="d" * 64,
                        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
                        active_organization_id=ids["org_a"]),
            UserSession(user_id=ids["shared"], token_hash="e" * 64, csrf_hash="f" * 64,
                        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
                        active_organization_id=ids["org_b"]),
        ])
    user_admin.update_membership(
        actor_id=ids["manager"], organization_id=ids["org_a"], branch_id=None,
        membership_id=ids["shared_a"], is_active=False,
    )
    with scope() as db:
        a = db.get(Membership, ids["shared_a"])
        b = db.get(Membership, ids["shared_b"])
        assert a.is_active is False
        assert a.branch_id == branch_id
        assert b.is_active is True
        sessions = db.scalars(select(UserSession).where(UserSession.user_id == ids["shared"])).all()
        assert next(s for s in sessions if s.active_organization_id == ids["org_a"]).revoked_at is not None
        assert next(s for s in sessions if s.active_organization_id == ids["org_b"]).revoked_at is None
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
            actor_id=ids["owner"], organization_id=ids["org_a"], branch_id=None,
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
        actor_id=ids["owner"], organization_id=ids["org_a"], branch_id=None,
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
        actor_id=ids["owner"], organization_id=ids["org_a"],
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


def test_membership_profile_overrides_are_local_to_one_business(monkeypatch):
    engine, scope = _database(monkeypatch)
    ids = _identity(scope)
    user_admin.update_membership(
        actor_id=ids["manager"], organization_id=ids["org_a"], branch_id=None,
        membership_id=ids["shared_a"], display_name="نام مخصوص سازمان الف",
        phone="09120000001", email="a@example.test",
    )
    with scope() as db:
        a = db.get(Membership, ids["shared_a"])
        b = db.get(Membership, ids["shared_b"])
        assert a.display_name_override == "نام مخصوص سازمان الف"
        assert a.phone_override == "09120000001"
        assert a.email_override == "a@example.test"
        assert b.display_name_override is None
        assert b.phone_override is None
    engine.dispose()


def test_organization_manager_can_move_membership_to_its_own_branch(monkeypatch):
    engine, scope = _database(monkeypatch)
    ids = _identity(scope)
    with scope() as db:
        branch = Branch(organization_id=ids["org_a"], code="A-1", name="Branch A1")
        db.add(branch)
        db.flush()
        branch_id = branch.id
    user_admin.update_membership(
        actor_id=ids["manager"], organization_id=ids["org_a"], branch_id=None,
        membership_id=ids["shared_a"], target_branch_id=branch_id,
    )
    with scope() as db:
        assert db.get(Membership, ids["shared_a"]).branch_id == branch_id
        assert db.get(Membership, ids["shared_b"]).branch_id is None
    engine.dispose()


def test_password_reset_code_is_sent_to_membership_contact_without_exposing_it(monkeypatch):
    from sana_core import config, sms
    engine, scope = _database(monkeypatch)
    ids = _identity(scope)
    with scope() as db:
        membership = db.get(Membership, ids["shared_a"])
        membership.phone_override = "09123456789"
    monkeypatch.setattr(config, "settings", lambda: SimpleNamespace(
        sms_ir_api_key="test-key", sms_ir_reset_template_id=123456,
        sms_ir_reset_parameter_name="CODE", sms_ir_timeout_seconds=5,
    ))
    sent = {}
    def fake_send(**kwargs):
        sent.update(kwargs)
        return "sms-message-1"
    monkeypatch.setattr(sms, "send_verification_code", fake_send)
    masked = user_security.send_password_reset_code(
        actor_id=ids["owner"], organization_id=ids["org_a"],
        target_user_id=ids["shared"],
    )
    assert masked.endswith("6789")
    assert len(sent["value"]) == 8 and sent["value"].isdigit()
    assert sent["mobile"] == "09123456789"
    with pytest.raises(PasswordRecoveryError, match="یک دقیقه"):
        user_security.send_password_reset_code(
            actor_id=ids["owner"], organization_id=ids["org_a"],
            target_user_id=ids["shared"],
        )
    with pytest.raises(PasswordRecoveryError):
        consume_password_reset(token="wrong-code", new_password="new-password-12345")
    consume_password_reset(token=sent["value"], new_password="new-password-12345")
    engine.dispose()


def test_non_owner_manager_cannot_deactivate_an_owner_membership(monkeypatch):
    engine, scope = _database(monkeypatch)
    ids = _identity(scope)
    with pytest.raises(user_admin.UserAdminError, match="مالک دیگر سازمان"):
        user_admin.update_membership(
            actor_id=ids["manager"], organization_id=ids["org_a"], branch_id=None,
            membership_id=ids["owner_membership"], is_active=False,
        )
    engine.dispose()


def test_branch_manager_cannot_reset_a_shared_account_across_businesses(monkeypatch):
    engine, scope = _database(monkeypatch)
    ids = _identity(scope)
    with pytest.raises(PasswordRecoveryError, match="حساب مشترک"):
        issue_password_reset(
            actor_id=ids["manager"], organization_id=ids["org_a"],
            target_user_id=ids["shared"],
        )
    engine.dispose()


def test_non_owner_manager_cannot_reset_organization_owner_password(monkeypatch):
    engine, scope = _database(monkeypatch)
    ids = _identity(scope)
    with pytest.raises(PasswordRecoveryError, match="مالک سازمان"):
        issue_password_reset(
            actor_id=ids["manager"], organization_id=ids["org_a"],
            target_user_id=ids["owner"],
        )
    engine.dispose()
