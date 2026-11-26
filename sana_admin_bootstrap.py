"""One-time, interactive bootstrap for the first SANA organization owner.

Run only after Alembic migrations. Secrets are prompted, never accepted as CLI args.
"""
from __future__ import annotations

import argparse
from getpass import getpass

from sqlalchemy import select

from sana_core.db import session_scope
from sana_core.events import record_event
from sana_core.models import (
    Branch, Membership, Organization, Permission, Person, Role, RolePermission, User,
)
from sana_core.security import hash_password


def validate_bootstrap_credentials(username: str, password: str, confirmation: str) -> None:
    normalized = (username or "").strip()
    if len(normalized) < 3 or len(normalized) > 100:
        raise ValueError("Username must contain between 3 and 100 characters.")
    if any(ch.isspace() for ch in normalized):
        raise ValueError("Username must not contain whitespace.")
    if len(password or "") < 12:
        raise ValueError("Password must contain at least 12 characters.")
    if password != confirmation:
        raise ValueError("Password confirmation does not match.")


def bootstrap_owner(*, username: str, display_name: str, password: str,
                    organization_code: str, organization_name: str,
                    branch_code: str, branch_name: str) -> tuple[str, str, str]:
    """Create the first owner, organization and branch in an empty SANA database."""
    if not organization_code.strip() or not branch_code.strip():
        raise ValueError("Organization and branch codes are required.")
    if not organization_name.strip() or not branch_name.strip() or not display_name.strip():
        raise ValueError("Owner, organization and branch names are required.")
    with session_scope() as db:
        if db.scalar(select(User.id).limit(1)) or db.scalar(select(Organization.id).limit(1)):
            raise RuntimeError("Bootstrap refused: users or organizations already exist.")
        permissions = db.scalars(select(Permission)).all()
        if not permissions:
            raise RuntimeError("No permissions are registered. Run all migrations first.")

        person = Person(person_type="employee", display_name=display_name.strip())
        organization = Organization(
            code=organization_code.strip().upper(),
            legal_name=organization_name.strip(),
            display_name=organization_name.strip(),
        )
        role = Role(code="organization_owner", title="مالک کسب‌وکار", is_system=True)
        db.add_all([person, organization, role])
        db.flush()

        branch = Branch(
            organization_id=organization.id,
            code=branch_code.strip().upper(),
            name=branch_name.strip(),
            branch_type="general",
        )
        user = User(
            person_id=person.id,
            username=username.strip(),
            password_hash=hash_password(password),
            is_active=True,
            is_superuser=False,
        )
        db.add_all([branch, user])
        db.flush()
        db.add_all([
            RolePermission(role_id=role.id, permission_id=permission.id)
            for permission in permissions
        ])
        db.add(Membership(
            user_id=user.id,
            organization_id=organization.id,
            branch_id=None,
            role_id=role.id,
            is_active=True,
        ))
        user_id, organization_id, branch_id = user.id, organization.id, branch.id

    record_event(
        organization_id=organization_id, branch_id=branch_id,
        actor_user_id=user_id, actor_type="owner",
        event_code="identity.owner.bootstrap", category="security",
        source="system", outcome="success",
        details={"bootstrap": "initial_owner_created"},
    )
    return user_id, organization_id, branch_id


def main() -> None:
    parser = argparse.ArgumentParser(description="Create the first SANA organization owner.")
    parser.add_argument("--username", required=True)
    parser.add_argument("--display-name", required=True)
    parser.add_argument("--organization-code", required=True)
    parser.add_argument("--organization-name", required=True)
    parser.add_argument("--branch-code", default="MAIN")
    parser.add_argument("--branch-name", default="شعبه مرکزی")
    args = parser.parse_args()

    print("این ابزار فقط برای پایگاه داده خالی و پس از اجرای Alembic است.")
    if input("برای ایجاد مالک اولیه، عبارت CREATE را وارد کنید: ").strip() != "CREATE":
        raise SystemExit("لغو شد.")
    password = getpass("گذرواژه مالک (حداقل ۱۲ نویسه): ")
    confirmation = getpass("تکرار گذرواژه: ")
    validate_bootstrap_credentials(args.username, password, confirmation)

    ids = bootstrap_owner(
        username=args.username, display_name=args.display_name, password=password,
        organization_code=args.organization_code, organization_name=args.organization_name,
        branch_code=args.branch_code, branch_name=args.branch_name,
    )
    print("مالک اولیه با موفقیت ایجاد شد.")
    print(f"user_id={ids[0]}")
    print(f"organization_id={ids[1]}")
    print(f"branch_id={ids[2]}")
    print("گذرواژه در خروجی چاپ یا در فایل ذخیره نشده است.")


if __name__ == "__main__":
    main()
