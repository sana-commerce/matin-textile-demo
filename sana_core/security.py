"""Password hashing, persistent sessions and permission checks."""
from __future__ import annotations
import hashlib, hmac, secrets
from datetime import datetime, timedelta, timezone
from sqlalchemy import select, update, delete
from .config import settings
from .db import session_scope
from .models import User, UserSession, Membership, Role, RolePermission, Permission, Branch, Organization
from .identity_core_models import IdentityUserAccountLink  # register canonical identity metadata
from .access_control_models import AccessAuditLog  # register access-control metadata
from .events import record_event

def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()

def hash_password(password: str) -> str:
    if len(password) < 12:
        raise ValueError("Password must contain at least 12 characters.")
    salt = secrets.token_bytes(16)
    rounds = settings().password_iterations
    derived = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, rounds)
    return f"pbkdf2_sha256${rounds}${salt.hex()}${derived.hex()}"

def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, rounds, salt_hex, expected = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(rounds)).hex()
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False

def create_session(
    user_id: str, ip_address: str | None = None, user_agent: str | None = None,
    organization_id: str | None = None, actor_type: str = "employee",
) -> tuple[str, str]:
    raw_token = secrets.token_urlsafe(48)
    csrf_token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        db.add(UserSession(user_id=user_id, token_hash=_digest(raw_token), csrf_hash=_digest(csrf_token),
                           created_at=now, expires_at=now + timedelta(seconds=settings().session_ttl_seconds),
                           ip_address=ip_address, user_agent=(user_agent or "")[:500] or None))
        db.execute(update(User).where(User.id == user_id).values(last_login_at=now))
    record_event(
        organization_id=organization_id, actor_user_id=user_id, actor_type=actor_type,
        event_code="auth.login.success", category="security", source="web",
        outcome="success", ip_address=ip_address, user_agent=user_agent,
        details={"session_action": "created"},
    )
    return raw_token, csrf_token

def resolve_session(raw_token: str) -> str | None:
    if not raw_token:
        return None
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        row = db.scalar(select(UserSession).join(User, User.id == UserSession.user_id).where(
            UserSession.token_hash == _digest(raw_token), UserSession.revoked_at.is_(None),
            UserSession.expires_at > now, User.is_active.is_(True)))
        return row.user_id if row else None

def revoke_session(
    raw_token: str, organization_id: str | None = None,
    ip_address: str | None = None, user_agent: str | None = None,
) -> None:
    if not raw_token:
        return
    user_id = None
    with session_scope() as db:
        user_id = db.scalar(select(UserSession.user_id).where(
            UserSession.token_hash == _digest(raw_token),
            UserSession.revoked_at.is_(None),
        ))
        if user_id:
            db.execute(update(UserSession).where(
                UserSession.token_hash == _digest(raw_token),
                UserSession.revoked_at.is_(None),
            ).values(revoked_at=datetime.now(timezone.utc)))
    if user_id:
        record_event(
            organization_id=organization_id, actor_user_id=user_id,
            actor_type="employee", event_code="auth.logout", category="security",
            source="web", outcome="success", ip_address=ip_address,
            user_agent=user_agent, details={"session_action": "revoked"},
        )

def verify_csrf(raw_token: str, csrf_token: str) -> bool:
    if not raw_token or not csrf_token:
        return False
    with session_scope() as db:
        expected = db.scalar(select(UserSession.csrf_hash).where(
            UserSession.token_hash == _digest(raw_token), UserSession.revoked_at.is_(None),
            UserSession.expires_at > datetime.now(timezone.utc)))
    return bool(expected and hmac.compare_digest(expected, _digest(csrf_token)))

def has_permission(user_id: str, organization_id: str, permission_code: str, branch_id: str | None = None) -> bool:
    """Canonical Identity RBAC first; legacy Membership remains a migration fallback.

    Resolve the canonical identity in the caller's session scope. This preserves
    transaction/test isolation and ensures a canonical denial never falls back
    to a legacy role row.
    """
    from .access_control import evaluate_access, _audit, _now_utc

    with session_scope() as db:
        link = db.scalar(select(IdentityUserAccountLink).join(
            User, User.id == IdentityUserAccountLink.user_id
        ).where(
            IdentityUserAccountLink.user_id == user_id,
            User.is_active.is_(True),
        ))
        if link:
            if link.link_status != "active":
                _audit(
                    db, organization_id=organization_id, identity_id=link.identity_id,
                    membership_id=None, permission_code=permission_code,
                    resource_type=permission_code.split(".", 1)[0],
                    resource_id=None, decision="deny",
                    reason="identity_account_link_inactive", policy_version=None,
                    correlation_id=None, ip_address=None, now=_now_utc(),
                )
                return False
            return evaluate_access(
                db, identity_id=link.identity_id,
                organization_id=organization_id,
                permission_code=permission_code, branch_id=branch_id,
            ).allowed

        # Temporary compatibility path for accounts not yet linked to an Identity.
        stmt = select(Permission.id).join(RolePermission, RolePermission.permission_id == Permission.id).join(
            Role, Role.id == RolePermission.role_id).join(Membership, Membership.role_id == Role.id).join(User, User.id == Membership.user_id).where(
            User.is_active.is_(True), Membership.user_id == user_id, Membership.organization_id == organization_id,
            Membership.is_active.is_(True), Permission.code == permission_code)
        if branch_id is not None:
            stmt = stmt.where((Membership.branch_id == branch_id) | (Membership.branch_id.is_(None)))
        else:
            stmt = stmt.where(Membership.branch_id.is_(None))
        return db.scalar(stmt.limit(1)) is not None


def get_session_context(raw_token: str) -> dict | None:
    """Return the authenticated user's persisted organization/branch context."""
    if not raw_token:
        return None
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        row = db.scalar(select(UserSession).join(
            User, User.id == UserSession.user_id
        ).where(
            UserSession.token_hash == _digest(raw_token),
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > now,
            User.is_active.is_(True),
        ))
        if not row:
            return None
        return {
            "user_id": row.user_id,
            "organization_id": row.active_organization_id,
            "branch_id": row.active_branch_id,
        }


def set_session_context(
    raw_token: str, user_id: str, organization_id: str,
    branch_id: str | None = None,
) -> bool:
    """Persist active scope only when it is covered by an active membership."""
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        session = db.scalar(select(UserSession).join(
            User, User.id == UserSession.user_id
        ).where(
            UserSession.token_hash == _digest(raw_token),
            UserSession.user_id == user_id,
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > now,
            User.is_active.is_(True),
        ))
        if not session:
            return False
        membership = db.scalar(select(Membership.id).join(
            Organization, Organization.id == Membership.organization_id
        ).where(
            Membership.user_id == user_id,
            Membership.organization_id == organization_id,
            Membership.is_active.is_(True),
            Organization.is_active.is_(True),
            (((Membership.branch_id == branch_id) | Membership.branch_id.is_(None)) if branch_id else Membership.branch_id.is_(None)),
        ).limit(1))
        if not membership:
            return False
        if branch_id:
            branch_ok = db.scalar(select(Branch.id).join(
                Membership, Membership.branch_id == Branch.id
            ).where(
                Branch.id == branch_id,
                Branch.organization_id == organization_id,
                Branch.is_active.is_(True),
                Membership.user_id == user_id,
                Membership.organization_id == organization_id,
                Membership.is_active.is_(True),
            ).limit(1))
            if not branch_ok:
                global_membership = db.scalar(select(Membership.id).where(
                    Membership.user_id == user_id,
                    Membership.organization_id == organization_id,
                    Membership.is_active.is_(True),
                    Membership.branch_id.is_(None),
                ).limit(1))
                if not global_membership:
                    return False
            branch_org = db.scalar(select(Branch.id).where(
                Branch.id == branch_id,
                Branch.organization_id == organization_id,
                Branch.is_active.is_(True),
            ).limit(1))
            if not branch_org:
                return False
        session.active_organization_id = organization_id
        session.active_branch_id = branch_id
    record_event(
        organization_id=organization_id, branch_id=branch_id,
        actor_user_id=user_id, actor_type="employee",
        event_code="auth.organization.selected", category="security",
        source="web", outcome="success",
        details={"session_action": "scope_selected"},
    )
    return True

# Brute-force protection is deliberately independent of user existence. This avoids
# disclosing whether a username is registered and limits both account/IP pairs and
# noisy source addresses.
LOGIN_FAILURE_WINDOW_SECONDS = 15 * 60
LOGIN_FAILURE_IDENTITY_LIMIT = 8
LOGIN_FAILURE_IP_LIMIT = 40


def _login_identity_hash(username: str) -> str:
    normalized = (username or "").strip().casefold()
    return _digest(normalized)


def login_is_throttled(username: str, ip_address: str | None) -> bool:
    from sqlalchemy import func
    from .models import LoginAttempt
    now = datetime.now(timezone.utc)
    since = now - timedelta(seconds=LOGIN_FAILURE_WINDOW_SECONDS)
    identity_hash = _login_identity_hash(username)
    ip = (ip_address or "unknown")[:64]
    with session_scope() as db:
        identity_count = db.scalar(select(func.count()).select_from(LoginAttempt).where(
            LoginAttempt.identity_hash == identity_hash,
            LoginAttempt.ip_address == ip,
            LoginAttempt.attempted_at >= since,
        )) or 0
        ip_count = db.scalar(select(func.count()).select_from(LoginAttempt).where(
            LoginAttempt.ip_address == ip,
            LoginAttempt.attempted_at >= since,
        )) or 0
    return identity_count >= LOGIN_FAILURE_IDENTITY_LIMIT or ip_count >= LOGIN_FAILURE_IP_LIMIT


def record_failed_login(username: str, ip_address: str | None, user_agent: str | None = None) -> None:
    from .models import LoginAttempt
    now = datetime.now(timezone.utc)
    ip = (ip_address or "unknown")[:64]
    with session_scope() as db:
        db.add(LoginAttempt(
            identity_hash=_login_identity_hash(username),
            ip_address=ip,
            attempted_at=now,
        ))
        # Attempt counters are operational data, not the audit history. Keep this
        # table compact; the immutable event stream retains the security record.
        db.execute(
            delete(LoginAttempt).where(
                LoginAttempt.attempted_at < now - timedelta(days=1)
            )
        )
    record_event(
        event_code="auth.login.failure", category="security", severity="warning",
        outcome="failure", source="web", ip_address=ip, user_agent=user_agent,
        details={"reason": "invalid_credentials"},
    )


def clear_login_failures(username: str, ip_address: str | None) -> None:
    from .models import LoginAttempt
    with session_scope() as db:
        db.execute(delete(LoginAttempt).where(
            LoginAttempt.identity_hash == _login_identity_hash(username),
            LoginAttempt.ip_address == (ip_address or "unknown")[:64],
        ))

