"""PostgreSQL integration checks for legacy-to-canonical identity provisioning."""
from uuid import uuid4

from sqlalchemy import select, func

from sana_core.db import session_factory
from sana_core.models import Branch, Membership, Organization, Person, Role, User
from sana_core.party_models import Party
from sana_core.identity_core_models import (
    Identity, IdentityPartyLink, IdentityUserAccountLink,
)
from sana_core.access_control_models import (
    MembershipRoleAssignment, OrganizationMembership,
)
from sana_core.identity_bootstrap import (
    IdentityBootstrapError, ensure_identity_for_user_in_session,
    revoke_legacy_membership_grant_in_session,
    grant_explicit_legacy_membership_in_session,
)


def uid():
    return str(uuid4())


def main():
    db = session_factory()()
    try:
        org = Organization(code="IDP-" + uid()[:8], legal_name="Provisioning Org",
                           display_name="Provisioning Org")
        other_org = Organization(code="IDQ-" + uid()[:8], legal_name="Other Org",
                                 display_name="Other Org")
        db.add_all([org, other_org])
        db.flush()
        branch = Branch(organization_id=org.id, code="MAIN", name="Main")
        foreign_branch = Branch(organization_id=other_org.id, code="FOREIGN",
                                name="Foreign")
        role = Role(code="identity-provision-" + uid()[:8], title="Provisioning Role")
        person = Person(person_type="employee", display_name="Provisioning User")
        db.add_all([branch, foreign_branch, role, person])
        db.flush()
        party = Party(party_type="person", canonical_name="Provisioning User",
                      legacy_person_id=person.id)
        db.add(party)
        db.flush()
        user = User(person_id=person.id, username="identity-" + uid()[:8],
                    password_hash="not-used-in-this-test", is_active=True)
        db.add(user)
        db.flush()
        org_membership = Membership(user_id=user.id, organization_id=org.id,
                                    branch_id=branch.id, role_id=role.id,
                                    is_active=True)
        org_wide = Membership(user_id=user.id, organization_id=org.id,
                              branch_id=None, role_id=role.id, is_active=True)
        db.add_all([org_membership, org_wide])
        db.commit()

        identity_id = ensure_identity_for_user_in_session(db, user.id)
        db.commit()
        assert ensure_identity_for_user_in_session(db, user.id) == identity_id
        db.commit()

        link = db.scalar(select(IdentityUserAccountLink).where(
            IdentityUserAccountLink.user_id == user.id))
        assert link and link.identity_id == identity_id and link.link_status == "active"
        canonical = db.scalars(select(OrganizationMembership).where(
            OrganizationMembership.identity_id == identity_id,
            OrganizationMembership.organization_id == org.id)).all()
        assert len(canonical) == 1 and canonical[0].status == "active"
        assignments = db.scalars(select(MembershipRoleAssignment).where(
            MembershipRoleAssignment.membership_id == canonical[0].id)).all()
        scopes = {(a.scope_type, a.branch_id, a.status) for a in assignments}
        assert ("branch", branch.id, "active") in scopes
        assert ("organization", None, "active") in scopes
        assert len(assignments) == 2
        assert db.scalar(select(func.count()).select_from(IdentityPartyLink).where(
            IdentityPartyLink.identity_id == identity_id,
            IdentityPartyLink.party_id == party.id)) == 1

        # Existing canonical decisions are authoritative; legacy rows cannot restore them.
        organization_assignment = db.scalar(select(MembershipRoleAssignment).where(
            MembershipRoleAssignment.membership_id == canonical[0].id,
            MembershipRoleAssignment.scope_type == "organization"))
        organization_assignment.status = "revoked"
        db.commit()
        ensure_identity_for_user_in_session(db, user.id)
        db.commit()
        assert organization_assignment.status == "revoked"
        assert db.scalar(select(func.count()).select_from(MembershipRoleAssignment).where(
            MembershipRoleAssignment.membership_id == canonical[0].id,
            MembershipRoleAssignment.scope_type == "organization")) == 1

        # Explicit role changes revoke the old canonical grant and add the new one.
        replacement_role = Role(code="identity-replacement-" + uid()[:8],
                                title="Replacement Role")
        db.add(replacement_role)
        db.flush()
        org_membership.role_id = replacement_role.id
        revoke_legacy_membership_grant_in_session(
            db, identity_id=identity_id, organization_id=org.id,
            old_role_id=role.id, old_branch_id=branch.id,
            new_role_id=replacement_role.id, new_branch_id=branch.id,
            new_is_active=True,
        )
        grant_explicit_legacy_membership_in_session(
            db, identity_id=identity_id, membership=org_membership,
        )
        db.commit()
        branch_assignments = db.scalars(select(MembershipRoleAssignment).where(
            MembershipRoleAssignment.membership_id == canonical[0].id,
            MembershipRoleAssignment.branch_id == branch.id)).all()
        assert any(a.role_id == role.id and a.status == "revoked"
                   for a in branch_assignments)
        assert any(a.role_id == replacement_role.id and a.status == "active"
                   for a in branch_assignments)

        # Deactivation suspends the canonical grant; re-provisioning cannot revive it.
        org_membership.is_active = False
        revoke_legacy_membership_grant_in_session(
            db, identity_id=identity_id, organization_id=org.id,
            old_role_id=replacement_role.id, old_branch_id=branch.id,
            new_role_id=replacement_role.id, new_branch_id=branch.id,
            new_is_active=False,
        )
        ensure_identity_for_user_in_session(db, user.id)
        db.commit()
        suspended = db.scalar(select(MembershipRoleAssignment).where(
            MembershipRoleAssignment.membership_id == canonical[0].id,
            MembershipRoleAssignment.role_id == replacement_role.id,
            MembershipRoleAssignment.branch_id == branch.id))
        assert suspended and suspended.status == "suspended"

        # A branch from another organization must abort provisioning atomically.
        bad_user = User(username="bad-branch-" + uid()[:8],
                        password_hash="not-used-in-this-test", is_active=True)
        db.add(bad_user)
        db.flush()
        db.add(Membership(user_id=bad_user.id, organization_id=org.id,
                          branch_id=foreign_branch.id, role_id=role.id,
                          is_active=True))
        db.commit()
        try:
            ensure_identity_for_user_in_session(db, bad_user.id)
        except IdentityBootstrapError:
            db.rollback()
        else:
            raise AssertionError("foreign-organization branch must be rejected")
        assert db.scalar(select(IdentityUserAccountLink.id).where(
            IdentityUserAccountLink.user_id == bad_user.id)) is None

        # Suspended canonical identities are never silently reactivated.
        suspended_user = User(username="suspended-" + uid()[:8],
                              password_hash="not-used-in-this-test", is_active=True)
        db.add(suspended_user)
        db.flush()
        suspended_identity = Identity(identity_type="human", status="suspended")
        db.add(suspended_identity)
        db.flush()
        db.add(IdentityUserAccountLink(identity_id=suspended_identity.id,
                                       user_id=suspended_user.id,
                                       link_status="suspended"))
        db.commit()
        try:
            ensure_identity_for_user_in_session(db, suspended_user.id)
        except IdentityBootstrapError:
            db.rollback()
        else:
            raise AssertionError("suspended identity must not be auto-reactivated")
        assert db.get(Identity, suspended_identity.id).status == "suspended"

        print("PostgreSQL identity provisioning: idempotency, scope, party link, "
              "foreign-branch rejection and suspended-link safety passed.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
