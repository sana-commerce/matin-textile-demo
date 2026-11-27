"""Organization-scoped user and membership administration."""
from __future__ import annotations

from sqlalchemy import select, update

from .db import session_scope
from .events import record_event
from .models import (
    Branch, Membership, Organization, Person, Permission, Role, RolePermission, User, UserSession,
)
from .security import has_permission, hash_password
from .user_security import mark_initial_password_change_required
from .identity_core_models import Identity, IdentityUserAccountLink

class UserAdminError(ValueError):
    pass


_UNSET = object()


def _actor_permissions(db, actor_id: str, organization_id: str, branch_id: str | None) -> set[str]:
    link = db.scalar(select(IdentityUserAccountLink).where(
        IdentityUserAccountLink.user_id == actor_id
    ))
    if link:
        identity = db.get(Identity, link.identity_id)
        if link.link_status != "active" or not identity or identity.status != "active":
            return set()
        from .access_control_admin import _direct_permission_codes
        return _direct_permission_codes(db, identity.id, organization_id, branch_id)

    # Legacy fallback is limited to accounts not yet linked to canonical Identity.
    stmt = select(Permission.code).join(
        RolePermission, RolePermission.permission_id == Permission.id
    ).join(Membership, Membership.role_id == RolePermission.role_id).where(
        Membership.user_id == actor_id,
        Membership.organization_id == organization_id,
        Membership.is_active.is_(True),
    )
    if branch_id:
        stmt = stmt.where((Membership.branch_id == branch_id) | Membership.branch_id.is_(None))
    else:
        stmt = stmt.where(Membership.branch_id.is_(None))
    return set(db.scalars(stmt).all())


def list_users(*, actor_id: str, organization_id: str, branch_id: str | None = None) -> list[dict]:
    if not has_permission(actor_id, organization_id, "users.view", branch_id):
        raise UserAdminError("اجازه مشاهده کاربران را ندارید.")
    with session_scope() as db:
        stmt = select(User, Membership, Role, Branch, Person).join(
            Membership, Membership.user_id == User.id
        ).join(Role, Role.id == Membership.role_id).outerjoin(
            Branch, Branch.id == Membership.branch_id
        ).outerjoin(Person, Person.id == User.person_id).where(
            Membership.organization_id == organization_id,
        )
        if branch_id:
            stmt = stmt.where((Membership.branch_id == branch_id) | Membership.branch_id.is_(None))
        rows = db.execute(stmt.order_by(User.username, Role.title)).all()
        return [{
            "user_id": user.id, "membership_id": membership.id, "username": user.username,
            "active": user.is_active, "membership_active": membership.is_active, "role": role.title, "role_code": role.code,
            "branch": branch.name if branch else "همه شعب",
            "scope_branch_id": membership.branch_id,
            "display_name": membership.display_name_override or (person.display_name if person else user.username),
            "phone": membership.phone_override or (person.phone if person else None),
            "email": membership.email_override or (person.email if person else None),
        } for user, membership, role, branch, person in rows]


def role_permissions_are_assignable(role_codes: set[str], actor_codes: set[str]) -> bool:
    """A manager may only delegate permissions they already hold."""
    return role_codes.issubset(actor_codes)


def assignable_roles(*, actor_id: str, organization_id: str, branch_id: str | None = None) -> list[dict]:
    if not has_permission(actor_id, organization_id, "users.manage", branch_id):
        return []
    with session_scope() as db:
        allowed = _actor_permissions(db, actor_id, organization_id, branch_id)
        roles = db.scalars(select(Role).order_by(Role.title)).all()
        result = []
        for role in roles:
            if role.code == "organization_owner":
                continue
            codes = set(db.scalars(
                select(Permission.code).join(
                    RolePermission, RolePermission.permission_id == Permission.id
                ).where(RolePermission.role_id == role.id)
            ).all())
            if role_permissions_are_assignable(codes, allowed):
                result.append({"id": role.id, "code": role.code, "title": role.title})
        return result


def create_or_assign_user(
    *, actor_id: str, organization_id: str, branch_id: str | None,
    username: str, display_name: str, password: str, role_id: str,
    target_branch_id: str | None,
) -> str:
    username = (username or "").strip()
    display_name = (display_name or "").strip()
    if len(username) < 3 or len(username) > 100 or any(c.isspace() for c in username):
        raise UserAdminError("نام کاربری باید ۳ تا ۱۰۰ نویسه و بدون فاصله باشد.")
    if len(display_name) < 2 or len(display_name) > 180:
        raise UserAdminError("نام نمایشی معتبر نیست.")
    if not has_permission(actor_id, organization_id, "users.manage", branch_id):
        raise UserAdminError("اجازه مدیریت کاربران را ندارید.")
    if branch_id is None and target_branch_id is not None:
        # Organization-wide managers may assign a branch-specific membership.
        pass
    elif branch_id is not None and target_branch_id != branch_id:
        raise UserAdminError("مدیر شعبه فقط می‌تواند کاربر همان شعبه را مدیریت کند.")
    if target_branch_id:
        with session_scope() as db:
            valid_branch = db.scalar(select(Branch.id).where(
                Branch.id == target_branch_id,
                Branch.organization_id == organization_id,
                Branch.is_active.is_(True),
            ))
        if not valid_branch:
            raise UserAdminError("شعبه انتخاب‌شده معتبر یا فعال نیست.")
    with session_scope() as db:
        allowed = _actor_permissions(db, actor_id, organization_id, branch_id)
        role = db.get(Role, role_id)
        if not role or role.code == "organization_owner":
            raise UserAdminError("نقش انتخاب‌شده قابل واگذاری نیست.")
        role_codes = set(db.scalars(
            select(Permission.code).join(
                RolePermission, RolePermission.permission_id == Permission.id
            ).where(RolePermission.role_id == role.id)
        ).all())
        if not role_permissions_are_assignable(role_codes, allowed):
            raise UserAdminError("نمی‌توانید نقشی با دسترسی بیشتر از سطح دسترسی خود واگذار کنید.")
        user = db.scalar(select(User).where(User.username == username))
        created = user is None
        if created:
            if len(password or "") < 12:
                raise UserAdminError("برای حساب جدید گذرواژه‌ای با حداقل ۱۲ نویسه تعیین کنید.")
            person = Person(person_type="employee", display_name=display_name)
            db.add(person)
            db.flush()
            user = User(
                person_id=person.id, username=username,
                password_hash=hash_password(password), is_active=True,
                is_superuser=False,
            )
            db.add_all([person, user])
            db.flush()
            mark_initial_password_change_required(db, user.id)
        elif not user.is_active:
            raise UserAdminError("این حساب کاربری غیرفعال است؛ ابتدا باید از مسیر امن فعال‌سازی شود.")
        elif password:
            raise UserAdminError("برای حساب موجود، گذرواژه از این فرم تغییر نمی‌کند.")
        existing = db.scalar(select(Membership).where(
            Membership.user_id == user.id,
            Membership.organization_id == organization_id,
            Membership.branch_id == target_branch_id,
            Membership.role_id == role_id,
        ))
        if existing and existing.is_active:
            raise UserAdminError("این کاربر از قبل همین نقش و محدوده دسترسی را دارد.")
        if existing:
            existing.is_active = True
        else:
            db.add(Membership(
                user_id=user.id, organization_id=organization_id,
                branch_id=target_branch_id, role_id=role_id, is_active=True,
            ))
        # Flush the pending legacy membership first because sessions disable autoflush.
        db.flush()
        # Provision canonical Identity in the same transaction as the legacy
        # membership write; a failed bridge rolls back both changes.
        from .identity_bootstrap import (
            ensure_identity_for_user_in_session,
            grant_explicit_legacy_membership_in_session,
        )
        identity_id = ensure_identity_for_user_in_session(db, user.id)
        assigned_membership = db.scalar(select(Membership).where(
            Membership.user_id == user.id,
            Membership.organization_id == organization_id,
            Membership.branch_id == target_branch_id,
            Membership.role_id == role_id,
        ))
        grant_explicit_legacy_membership_in_session(
            db, identity_id=identity_id, membership=assigned_membership,
        )
        user_id = user.id
        role_code = role.code
    record_event(
        organization_id=organization_id, branch_id=target_branch_id,
        actor_user_id=actor_id, actor_type="manager",
        event_code="identity.user.created" if created else "identity.membership.assigned",
        category="identity", source="web", outcome="success",
        entity_type="user", entity_id=user_id,
        details={"username": username, "role_code": role_code,
                 "scope": "branch" if target_branch_id else "organization"},
    )
    return user_id


def _assert_not_last_owner(db, organization_id: str, membership: Membership) -> None:
    """Serialize owner changes on the organization row, then protect its final owner."""
    db.scalar(select(Organization).where(
        Organization.id == organization_id
    ).with_for_update())
    current_role = db.get(Role, membership.role_id)
    if not current_role or current_role.code != "organization_owner":
        return
    active_owners = db.execute(
        select(Membership.id).join(Role, Role.id == Membership.role_id).where(
            Membership.organization_id == organization_id,
            Membership.is_active.is_(True),
            Role.code == "organization_owner",
            Membership.id != membership.id,
        ).limit(1)
    ).first()
    if not active_owners:
        raise UserAdminError("این عملیات مجاز نیست؛ سازمان باید دست‌کم یک مالک فعال داشته باشد.")


def update_membership(
    *, actor_id: str, organization_id: str, branch_id: str | None,
    membership_id: str, role_id: str | None = None,
    target_branch_id: str | None | object = _UNSET, is_active: bool | None = None,
    display_name: str | None | object = _UNSET,
    phone: str | None | object = _UNSET,
    email: str | None | object = _UNSET,
) -> None:
    """Edit, deactivate or reactivate one membership without deleting history."""
    if not has_permission(actor_id, organization_id, "users.manage", branch_id):
        raise UserAdminError("اجازه مدیریت کاربران را ندارید.")
    with session_scope() as db:
        membership = db.scalar(select(Membership).where(
            Membership.id == membership_id,
            Membership.organization_id == organization_id,
        ).with_for_update())
        if not membership:
            raise UserAdminError("عضویت موردنظر در این کسب‌وکار پیدا نشد.")
        from .identity_bootstrap import (
            ensure_identity_for_user_in_session,
            grant_explicit_legacy_membership_in_session,
            revoke_legacy_membership_grant_in_session,
        )
        identity_id = ensure_identity_for_user_in_session(db, membership.user_id)
        old_role_id = membership.role_id
        old_branch_id = membership.branch_id
        old_is_active = membership.is_active
        if branch_id is not None:
            if membership.branch_id != branch_id:
                raise UserAdminError("مدیر شعبه فقط می‌تواند عضویت‌های همان شعبه را تغییر دهد.")
            if target_branch_id is not _UNSET and target_branch_id is not ... and target_branch_id != branch_id:
                raise UserAdminError("انتقال عضویت به شعبه دیگر مجاز نیست.")
        elif target_branch_id is not _UNSET and target_branch_id is not ... and target_branch_id is not None:
            valid_branch = db.scalar(select(Branch.id).where(
                Branch.id == target_branch_id,
                Branch.organization_id == organization_id,
                Branch.is_active.is_(True),
            ))
            if not valid_branch:
                raise UserAdminError("شعبه مقصد معتبر یا فعال نیست.")
        new_role = db.get(Role, role_id) if role_id else db.get(Role, membership.role_id)
        if not new_role or (new_role.code == "organization_owner" and role_id):
            raise UserAdminError("نقش مالک از این مسیر قابل واگذاری یا تغییر نیست.")
        if role_id:
            allowed = _actor_permissions(db, actor_id, organization_id, branch_id)
            role_codes = set(db.scalars(
                select(Permission.code).join(
                    RolePermission, RolePermission.permission_id == Permission.id
                ).where(RolePermission.role_id == new_role.id)
            ).all())
            if not role_permissions_are_assignable(role_codes, allowed):
                raise UserAdminError("نمی‌توانید نقشی با دسترسی بیشتر از سطح دسترسی خود واگذار کنید.")
        old_role = db.get(Role, membership.role_id)
        if old_role and old_role.code == "organization_owner":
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
                raise UserAdminError("مدیریت عضویت مالک سازمان فقط در اختیار مالک دیگر سازمان است.")
            if target_branch_id is not _UNSET and target_branch_id is not ... and target_branch_id is not None:
                raise UserAdminError("عضویت مالک سازمان باید در محدوده کل سازمان باقی بماند.")
        changing_owner = (
            (is_active is False or (role_id and role_id != membership.role_id))
            and old_role and old_role.code == "organization_owner"
        )
        if changing_owner:
            _assert_not_last_owner(db, organization_id, membership)
        final_branch = membership.branch_id if target_branch_id is _UNSET or target_branch_id is ... else target_branch_id
        access_changed = (
            is_active is False
            or (role_id is not None and role_id != membership.role_id)
            or (target_branch_id is not _UNSET and target_branch_id is not ... and target_branch_id != membership.branch_id)
        )
        duplicate = db.scalar(select(Membership.id).where(
            Membership.user_id == membership.user_id,
            Membership.organization_id == organization_id,
            Membership.branch_id == final_branch,
            Membership.role_id == new_role.id,
            Membership.id != membership.id,
        ).limit(1))
        if duplicate:
            raise UserAdminError("عضویت دیگری با همین نقش و محدوده وجود دارد؛ ابتدا همان عضویت را ویرایش کنید.")
        if is_active is not None:
            membership.is_active = is_active
        if role_id:
            membership.role_id = new_role.id
        if target_branch_id is not _UNSET and target_branch_id is not ...:
            membership.branch_id = target_branch_id
        if display_name is not _UNSET and display_name is not ...:
            value = (display_name or "").strip()
            if value and len(value) > 240:
                raise UserAdminError("نام نمایشی حداکثر باید ۲۴۰ نویسه باشد.")
            membership.display_name_override = value or None
        if phone is not _UNSET and phone is not ...:
            value = (phone or "").strip()
            if value and len(value) > 40:
                raise UserAdminError("شماره تماس معتبر نیست.")
            membership.phone_override = value or None
        if email is not _UNSET and email is not ...:
            value = (email or "").strip()
            if value and (len(value) > 254 or "@" not in value):
                raise UserAdminError("نشانی ایمیل معتبر نیست.")
            membership.email_override = value or None
        if access_changed:
            from datetime import datetime, timezone
            db.execute(update(UserSession).where(
                UserSession.user_id == membership.user_id,
                UserSession.active_organization_id == organization_id,
                UserSession.revoked_at.is_(None),
            ).values(revoked_at=datetime.now(timezone.utc)))
        membership_access_changed = (
            old_role_id != membership.role_id
            or old_branch_id != membership.branch_id
            or old_is_active != membership.is_active
        )
        if membership_access_changed:
            revoke_legacy_membership_grant_in_session(
                db, identity_id=identity_id, organization_id=organization_id,
                old_role_id=old_role_id, old_branch_id=old_branch_id,
                new_role_id=membership.role_id, new_branch_id=membership.branch_id,
                new_is_active=membership.is_active,
            )
            # New roles/scopes are explicit grants; reactivation never revives
            # an existing suspended/revoked canonical assignment.
            ensure_identity_for_user_in_session(db, membership.user_id)
            if membership.is_active:
                grant_explicit_legacy_membership_in_session(
                    db, identity_id=identity_id, membership=membership,
                )
        target_user_id = membership.user_id
        final_role_code = new_role.code
        final_active = membership.is_active
        final_branch_id = membership.branch_id
        changed_fields = [name for name, value in (
            ("role", role_id), ("branch_scope", target_branch_id),
            ("display_name", display_name), ("phone", phone), ("email", email),
            ("active_status", is_active),
        ) if value is not None and value is not _UNSET and value is not ...]
    record_event(
        organization_id=organization_id, branch_id=final_branch_id,
        actor_user_id=actor_id, actor_type="manager",
        event_code="identity.membership.updated" if final_active else "identity.membership.deactivated",
        category="identity", source="web", outcome="success",
        entity_type="membership", entity_id=membership_id,
        details={"target_user_id": target_user_id, "role_code": final_role_code,
                 "is_active": final_active, "changed_fields": changed_fields},
    )
