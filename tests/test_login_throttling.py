from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from sana_core import security
from sana_core.models import LoginAttempt


def _database_scope():
    engine = create_engine("sqlite://")
    LoginAttempt.__table__.create(engine)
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

    return engine, scope


def test_identity_and_ip_failures_trigger_throttle_and_success_clears():
    engine, scope = _database_scope()
    try:
        with patch.object(security, "session_scope", scope), patch.object(
            security, "record_event"
        ):
            for _ in range(security.LOGIN_FAILURE_IDENTITY_LIMIT):
                security.record_failed_login("Manager", "192.0.2.10")
            assert security.login_is_throttled("manager", "192.0.2.10")
            assert not security.login_is_throttled("manager", "192.0.2.11")
            security.clear_login_failures("MANAGER", "192.0.2.10")
            assert not security.login_is_throttled("manager", "192.0.2.10")
    finally:
        engine.dispose()


def test_ip_wide_throttle_limits_username_rotation():
    engine, scope = _database_scope()
    try:
        with patch.object(security, "session_scope", scope), patch.object(
            security, "record_event"
        ):
            for index in range(security.LOGIN_FAILURE_IP_LIMIT):
                security.record_failed_login(f"user-{index}", "198.51.100.4")
            assert security.login_is_throttled("a-new-username", "198.51.100.4")
    finally:
        engine.dispose()


def test_failure_audit_event_does_not_include_username():
    engine, scope = _database_scope()
    try:
        with patch.object(security, "session_scope", scope), patch.object(
            security, "record_event"
        ) as audit:
            security.record_failed_login("secret-admin-name", "203.0.113.8", "Browser")
        kwargs = audit.call_args.kwargs
        assert kwargs["event_code"] == "auth.login.failure"
        assert kwargs["outcome"] == "failure"
        assert kwargs["ip_address"] == "203.0.113.8"
        assert "secret-admin-name" not in str(kwargs)
    finally:
        engine.dispose()
