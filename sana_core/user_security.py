"""Secure password reset and first-login password-change workflow."""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import DateTime, ForeignKey, String, select, update
from sqlalchemy.orm import Mapped, mapped_column

from .db import session_scope
from .events import record_event
from .models import Base, Membership, Organization, Person, Role, User, UserSession
from .security import hash_password, has_permission

RESET_TTL_MINUTES = 30
RESET_COOLDOWN_SECONDS = 60


def _token_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class UserSecurityState(Base):
    __tablename__ = "user_security_states"

    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    must_change_password: Mapped[bool] = mapped_column(default=False, nullable=False)
    password_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PasswordResetToken(Base):
    __tablename__ = "password_reset_tokens"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    requested_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class PasswordRecoveryError(ValueError):
    pass


def requires_password_change(user_id: str) -> bool:
    with session_scope() as db:
        state = db.get(UserSecurityState, user_id)
        return bool(state and state.must_change_password)


def mark_initial_password_change_required(db, user_id: str) -> None:
    state = db.get(UserSecurityState, user_id)
    if state is None:
        state = UserSecurityState(user_id=user_id, must_change_password=True)
        db.add(state)
    else:
        state.must_change_password = True


def issue_password_reset(
    *, actor_id: str, organization_id: str, target_user_id: str,
    branch_id: str | None = None,
) -> str:
    """Issue a one-time secret for delivery by a trusted SMS/email adapter.

    The raw token is returned once to the caller and must never be logged or rendered
    in a manager page. Only its SHA-256 digest is persisted.
    """
    if not has_permission(actor_id, organization_id, "users.manage", branch_id):
        raise PasswordRecoveryError("اجازه بازیابی گذرواژه را ندارید.")
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        org = db.scalar(
            select(Organization).where(Organization.id == organization_id).with_for_update()
        )
        if not org or not org.is_active:
            raise PasswordRecoveryError("کسب‌وکار فعال نیست.")
        membership_stmt = select(Membership.id).where(
            Membership.user_id == target_user_id,
            Membership.organization_id == organization_id,
            Membership.is_active.is_(True),
        )
        if branch_id is not None:
            membership_stmt = membership_stmt.where(
                (Membership.branch_id == branch_id) | Membership.branch_id.is_(None)
            )
        if not db.scalar(membership_stmt.limit(1)):
            raise PasswordRecoveryError("کاربر در محدوده مجاز این کسب‌وکار عضویت فعال ندارد.")
        active_orgs = set(db.scalars(select(Membership.organization_id).where(
            Membership.user_id == target_user_id, Membership.is_active.is_(True)
        )).all())
        target_is_owner = db.scalar(select(Membership.id).join(
            Role, Role.id == Membership.role_id
        ).where(
            Membership.user_id == target_user_id,
            Membership.organization_id == organization_id,
            Membership.is_active.is_(True),
            Role.code == "organization_owner",
        ).limit(1))
        if len(active_orgs) > 1 or target_is_owner:
            actor_is_owner = db.scalar(select(Membership.id).join(
                Role, Role.id == Membership.role_id
            ).where(
                Membership.user_id == actor_id,
                Membership.organization_id == organization_id,
                Membership.is_active.is_(True),
                Membership.branch_id.is_(None),
                Role.code == "organization_owner",
            ).limit(1))
            if not actor_is_owner:
                raise PasswordRecoveryError("بازیابی حساب مشترک بین چند کسب‌وکار فقط با مجوز مالک سازمان ممکن است.")
        recent_request = db.scalar(select(PasswordResetToken.id).where(
            PasswordResetToken.user_id == target_user_id,
            PasswordResetToken.created_at >= now - timedelta(seconds=RESET_COOLDOWN_SECONDS),
        ).limit(1))
        if recent_request:
            raise PasswordRecoveryError("برای این حساب به‌تازگی کد بازیابی صادر شده است؛ یک دقیقه دیگر تلاش کنید.")
        raw = ""
        for _ in range(10):
            candidate = f"{secrets.randbelow(100_000_000):08d}"
            if not db.scalar(select(PasswordResetToken.id).where(
                PasswordResetToken.token_hash == _token_hash(candidate)
            ).limit(1)):
                raw = candidate
                break
        if not raw:
            raise PasswordRecoveryError("تولید کد بازیابی امن ممکن نشد؛ دوباره تلاش کنید.")
        db.execute(
            update(PasswordResetToken).where(
                PasswordResetToken.user_id == target_user_id,
                PasswordResetToken.used_at.is_(None),
            ).values(used_at=now)
        )
        import uuid
        db.add(PasswordResetToken(
            id=str(uuid.uuid4()), user_id=target_user_id,
            token_hash=_token_hash(raw), created_at=now,
            expires_at=now + timedelta(minutes=RESET_TTL_MINUTES),
            requested_by=actor_id,
        ))
    record_event(
        organization_id=organization_id, branch_id=branch_id,
        actor_user_id=actor_id, actor_type="manager",
        event_code="identity.password_reset.issued", category="identity",
        source="web", outcome="success", entity_type="user",
        entity_id=target_user_id,
        details={"expires_in_minutes": RESET_TTL_MINUTES, "delivery": "one_time_code"},
    )
    return raw



def send_password_reset_code(
    *, actor_id: str, organization_id: str, target_user_id: str,
    branch_id: str | None = None,
) -> str:
    """Issue a short-lived numeric code and deliver it to the scoped contact."""
    from .config import settings
    from .sms import SmsDeliveryError, send_verification_code

    if not has_permission(actor_id, organization_id, "users.manage", branch_id):
        raise PasswordRecoveryError("اجازه بازیابی گذرواژه را ندارید.")
    cfg = settings()
    if not cfg.sms_ir_api_key or not cfg.sms_ir_reset_template_id:
        raise PasswordRecoveryError("اتصال SMS.ir یا شناسه قالب بازیابی هنوز پیکربندی نشده است.")
    with session_scope() as db:
        membership_stmt = select(Membership).where(
            Membership.user_id == target_user_id,
            Membership.organization_id == organization_id,
            Membership.is_active.is_(True),
        )
        if branch_id is not None:
            membership_stmt = membership_stmt.where(
                (Membership.branch_id == branch_id) | Membership.branch_id.is_(None)
            )
        memberships = db.scalars(membership_stmt).all()
        user = db.get(User, target_user_id)
        person = db.get(Person, user.person_id) if user and user.person_id else None
        if not memberships or not user or not user.is_active:
            raise PasswordRecoveryError("کاربر فعال در محدوده این کسب‌وکار پیدا نشد.")
        if branch_id is None:
            global_membership = next((m for m in memberships if m.branch_id is None), None)
            local_phones = {m.phone_override for m in memberships if m.phone_override}
            if global_membership:
                scoped_phone = global_membership.phone_override
            elif len(local_phones) == 1:
                scoped_phone = next(iter(local_phones))
            elif len(local_phones) > 1:
                raise PasswordRecoveryError("برای عضویت‌های چندشعبه‌ای شماره‌های متفاوت ثبت شده؛ شماره سازمانی یا شعبه مشخص کنید.")
            else:
                scoped_phone = None
        else:
            chosen = next((m for m in memberships if m.branch_id == branch_id), None)
            if chosen is None:
                chosen = next((m for m in memberships if m.branch_id is None), None)
            scoped_phone = chosen.phone_override if chosen else None
        mobile = scoped_phone or (person.phone if person else None)
        if not mobile:
            raise PasswordRecoveryError("برای این عضویت شماره همراه ثبت نشده است.")
    code = issue_password_reset(
        actor_id=actor_id, organization_id=organization_id,
        target_user_id=target_user_id, branch_id=branch_id,
    )
    try:
        message_id = send_verification_code(
            api_key=cfg.sms_ir_api_key, mobile=mobile,
            template_id=cfg.sms_ir_reset_template_id,
            parameter_name=cfg.sms_ir_reset_parameter_name,
            value=code, timeout=cfg.sms_ir_timeout_seconds,
        )
    except SmsDeliveryError as exc:
        now = datetime.now(timezone.utc)
        with session_scope() as db:
            db.execute(update(PasswordResetToken).where(
                PasswordResetToken.user_id == target_user_id,
                PasswordResetToken.token_hash == _token_hash(code),
                PasswordResetToken.used_at.is_(None),
            ).values(used_at=now))
        record_event(
            organization_id=organization_id, branch_id=branch_id,
            actor_user_id=actor_id, actor_type="manager",
            event_code="identity.password_reset.delivery_failed", category="identity",
            source="sms", outcome="failure", entity_type="user", entity_id=target_user_id,
            details={"provider": "sms.ir"},
        )
        raise PasswordRecoveryError(str(exc)) from None
    record_event(
        organization_id=organization_id, branch_id=branch_id,
        actor_user_id=actor_id, actor_type="manager",
        event_code="identity.password_reset.sms_sent", category="identity",
        source="sms", outcome="success", entity_type="user", entity_id=target_user_id,
        details={"provider": "sms.ir", "message_id": message_id, "expires_in_minutes": RESET_TTL_MINUTES},
    )
    digits = "".join(ch for ch in mobile if ch.isdigit())
    return f"{digits[:3]}***{digits[-4:]}" if len(digits) >= 7 else "***"


def consume_password_reset(*, token: str, new_password: str) -> str:
    if len(new_password or "") < 12:
        raise PasswordRecoveryError("گذرواژه جدید باید حداقل ۱۲ نویسه داشته باشد.")
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        row = db.scalar(
            select(PasswordResetToken).where(
                PasswordResetToken.token_hash == _token_hash(token or ""),
                PasswordResetToken.used_at.is_(None),
                PasswordResetToken.expires_at > now,
            ).with_for_update()
        )
        if not row:
            raise PasswordRecoveryError("پیوند بازیابی نامعتبر، منقضی یا قبلاً استفاده شده است.")
        user = db.get(User, row.user_id)
        if not user or not user.is_active:
            raise PasswordRecoveryError("حساب کاربری فعال نیست.")
        row.used_at = now
        user.password_hash = hash_password(new_password)
        state = db.get(UserSecurityState, user.id)
        if state is None:
            state = UserSecurityState(user_id=user.id)
            db.add(state)
        state.must_change_password = False
        state.password_changed_at = now
        db.execute(update(UserSession).where(
            UserSession.user_id == user.id,
            UserSession.revoked_at.is_(None),
        ).values(revoked_at=now))
        user_id = user.id
    record_event(
        actor_user_id=user_id, actor_type="customer",
        event_code="identity.password_reset.completed", category="identity",
        source="web", outcome="success", entity_type="user", entity_id=user_id,
    )
    return user_id


def change_own_password(
    *, user_id: str, current_password: str, new_password: str,
    current_session_token: str | None = None,
) -> None:
    from .security import verify_password, _digest

    if len(new_password or "") < 12:
        raise PasswordRecoveryError("گذرواژه جدید باید حداقل ۱۲ نویسه داشته باشد.")
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        user = db.get(User, user_id)
        if not user or not user.is_active or not verify_password(current_password, user.password_hash):
            raise PasswordRecoveryError("گذرواژه فعلی صحیح نیست.")
        if secrets.compare_digest(current_password, new_password):
            raise PasswordRecoveryError("گذرواژه جدید باید با گذرواژه فعلی متفاوت باشد.")
        user.password_hash = hash_password(new_password)
        state = db.get(UserSecurityState, user_id)
        if state is None:
            state = UserSecurityState(user_id=user_id)
            db.add(state)
        state.must_change_password = False
        state.password_changed_at = now
        stmt = update(UserSession).where(
            UserSession.user_id == user_id, UserSession.revoked_at.is_(None)
        )
        if current_session_token:
            stmt = stmt.where(UserSession.token_hash != _digest(current_session_token))
        db.execute(stmt.values(revoked_at=now))
    record_event(
        actor_user_id=user_id, actor_type="employee",
        event_code="identity.password.changed", category="identity",
        source="web", outcome="success", entity_type="user", entity_id=user_id,
    )
