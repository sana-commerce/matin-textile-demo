"""Safe, idempotent bridge from legacy User/Membership rows to canonical Identity.

The legacy tables remain intact. Existing canonical links and grants are never
silently reactivated or overwritten by this bootstrap.
"""
from __future__ import annotations

from sqlalchemy import select

from .db import session_scope
from .models import Branch, Membership, Organization, Person, User
from .identity_core_models import Identity, IdentityPartyLink, IdentityUserAccountLink
from .access_control_models import (
    MembershipRoleAssignment,
    OrganizationMembership,
)
from .party_models import Party


class IdentityBootstrapError(RuntimeError):
    """A legacy account cannot be safely provisioned into canonical identity."""


def ensure_identity_for_user_in_session(db, user_id: str) -> str:
    """Create missing canonical identity records for one legacy account.

    Caller owns the transaction. Row locking serializes concurrent first-login
    provisioning. Canonical records already present are treated as authoritative.
    """
    user = db.scalar(
        select(User).where(User.id == user_id).with_for_update()
    )
    if not user or not user.is_active:
        raise IdentityBootstrapError("حساب کاربری فعال نیست.")

    link = db.scalar(
        select(IdentityUserAccountLink).where(
            IdentityUserAccountLink.user_id == user_id
        )
    )
    created_link = link is None
    if link:
        identity = db.get(Identity, link.identity_id)
        if not identity or identity.status != "active" or link.link_status != "active":
            raise IdentityBootstrapError(
                "پیوند هویت این حساب غیرفعال است و فعال‌سازی خودکار مجاز نیست."
            )
    else:
        person = db.get(Person, user.person_id) if user.person_id else None
        identity = Identity(
            identity_type="human",
            status="active",
            display_label=(person.display_name if person else user.username)[:180],
        )
        db.add(identity)
        db.flush()
        link = IdentityUserAccountLink(
            identity_id=identity.id,
            user_id=user.id,
            link_status="active",
        )
        db.add(link)
        db.flush()

    if created_link:
        memberships = db.scalars(
            select(Membership)
            .where(Membership.user_id == user.id)
            .order_by(Membership.organization_id, Membership.id)
        ).all()
    
        for legacy in memberships:
            organization = db.get(Organization, legacy.organization_id)
            if not organization:
                raise IdentityBootstrapError("سازمان عضویت قدیمی پیدا نشد.")
            if legacy.branch_id:
                branch = db.get(Branch, legacy.branch_id)
                if (
                    not branch
                    or branch.organization_id != legacy.organization_id
                ):
                    raise IdentityBootstrapError(
                        "شعبه عضویت با سازمان همان عضویت تطابق ندارد؛ تبدیل متوقف شد."
                    )
    
            canonical_membership = db.scalar(
                select(OrganizationMembership).where(
                    OrganizationMembership.identity_id == identity.id,
                    OrganizationMembership.organization_id == legacy.organization_id,
                )
            )
            if not canonical_membership:
                active_legacy_in_org = db.scalar(
                    select(Membership.id).where(
                        Membership.user_id == user.id,
                        Membership.organization_id == legacy.organization_id,
                        Membership.is_active.is_(True),
                    ).limit(1)
                )
                active = bool(user.is_active and organization.is_active and active_legacy_in_org)
                canonical_membership = OrganizationMembership(
                    identity_id=identity.id,
                    organization_id=legacy.organization_id,
                    status="active" if active else "suspended",
                    joined_at=legacy.created_at if active else None,
                    suspended_at=None if active else legacy.updated_at,
                )
                db.add(canonical_membership)
                db.flush()
    
            scope_type = "branch" if legacy.branch_id else "organization"
            assignment = db.scalar(
                select(MembershipRoleAssignment).where(
                    MembershipRoleAssignment.membership_id == canonical_membership.id,
                    MembershipRoleAssignment.role_id == legacy.role_id,
                    MembershipRoleAssignment.scope_type == scope_type,
                    MembershipRoleAssignment.branch_id == legacy.branch_id,
                ).limit(1)
            )
            if not assignment:
                active = bool(
                    user.is_active
                    and organization.is_active
                    and legacy.is_active
                    and canonical_membership.status == "active"
                )
                db.add(
                    MembershipRoleAssignment(
                        membership_id=canonical_membership.id,
                        role_id=legacy.role_id,
                        scope_type=scope_type,
                        branch_id=legacy.branch_id,
                        status="active" if active else "suspended",
                    )
                )
    # Link a legacy person to its canonical Party when one already exists.
    if user.person_id:
        party = db.scalar(
            select(Party).where(Party.legacy_person_id == user.person_id)
        )
        if party:
            party_link = db.scalar(
                select(IdentityPartyLink).where(
                    IdentityPartyLink.identity_id == identity.id,
                    IdentityPartyLink.party_id == party.id,
                    IdentityPartyLink.relationship_type == "represents",
                )
            )
            if not party_link:
                db.add(
                    IdentityPartyLink(
                        identity_id=identity.id,
                        party_id=party.id,
                        relationship_type="represents",
                        is_primary=True,
                    )
                )

    db.flush()
    return identity.id


def ensure_identity_for_user(user_id: str) -> str:
    """Transactional convenience wrapper for login and user administration."""
    with session_scope() as db:
        return ensure_identity_for_user_in_session(db, user_id)

def revoke_legacy_membership_grant_in_session(
    db, *, identity_id: str, organization_id: str,
    old_role_id: str, old_branch_id: str | None,
    new_role_id: str, new_branch_id: str | None,
    new_is_active: bool,
) -> None:
    """Reconcile one explicit legacy-admin change without reviving old grants."""
    changed = old_role_id != new_role_id or old_branch_id != new_branch_id
    deactivated = not new_is_active
    if not changed and not deactivated:
        return
    canonical_membership = db.scalar(
        select(OrganizationMembership).where(
            OrganizationMembership.identity_id == identity_id,
            OrganizationMembership.organization_id == organization_id,
        )
    )
    if not canonical_membership:
        return
    old_scope = "branch" if old_branch_id else "organization"
    old_assignment = db.scalar(
        select(MembershipRoleAssignment).where(
            MembershipRoleAssignment.membership_id == canonical_membership.id,
            MembershipRoleAssignment.role_id == old_role_id,
            MembershipRoleAssignment.scope_type == old_scope,
            MembershipRoleAssignment.branch_id == old_branch_id,
            MembershipRoleAssignment.status == "active",
        ).with_for_update()
    )
    if old_assignment:
        old_assignment.status = "revoked" if changed else "suspended"

def grant_explicit_legacy_membership_in_session(db, *, identity_id: str,
                                                 membership: Membership) -> None:
    """Apply a newly requested admin grant without reviving old canonical rows."""
    organization = db.get(Organization, membership.organization_id)
    if not organization or not organization.is_active or not membership.is_active:
        return
    if membership.branch_id:
        branch = db.get(Branch, membership.branch_id)
        if not branch or branch.organization_id != membership.organization_id or not branch.is_active:
            raise IdentityBootstrapError("شعبه عضویت با سازمان تطابق ندارد یا فعال نیست.")
    canonical_membership = db.scalar(
        select(OrganizationMembership).where(
            OrganizationMembership.identity_id == identity_id,
            OrganizationMembership.organization_id == membership.organization_id,
        )
    )
    if not canonical_membership:
        canonical_membership = OrganizationMembership(
            identity_id=identity_id, organization_id=membership.organization_id,
            status="active", joined_at=membership.created_at,
        )
        db.add(canonical_membership)
        db.flush()
    if canonical_membership.status != "active":
        return
    scope_type = "branch" if membership.branch_id else "organization"
    existing = db.scalar(
        select(MembershipRoleAssignment).where(
            MembershipRoleAssignment.membership_id == canonical_membership.id,
            MembershipRoleAssignment.role_id == membership.role_id,
            MembershipRoleAssignment.scope_type == scope_type,
            MembershipRoleAssignment.branch_id == membership.branch_id,
        ).limit(1)
    )
    if existing:
        return
    db.add(MembershipRoleAssignment(
        membership_id=canonical_membership.id, role_id=membership.role_id,
        scope_type=scope_type, branch_id=membership.branch_id, status="active",
    ))
