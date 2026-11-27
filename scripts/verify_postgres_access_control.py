"""PostgreSQL integration verification for SANA scoped authorization."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import select

from sana_core.db import session_factory
from sana_core.models import Branch, Organization, Permission, Role, RolePermission
from sana_core.identity_core_models import Identity
from sana_core.access_control_models import (
    AccessPolicy, AccessPolicyRule, IdentityDelegation,
    MembershipRoleAssignment, OrganizationMembership,
)
from sana_core.access_control import evaluate_access
from sana_core.access_control_admin import (
    AccessControlError, approve_delegation, assign_role, create_delegation,
)


def uid():
    return str(uuid4())


def main():
    db = session_factory()()
    try:
        org = Organization(
            code="AUTH-" + uid()[:8], legal_name="Authorization Test",
            display_name="Authorization Test",
        )
        db.add(org)
        db.flush()
        branch_a = Branch(organization_id=org.id, code="A", name="Branch A")
        branch_b = Branch(organization_id=org.id, code="B", name="Branch B")
        db.add_all([branch_a, branch_b])
        manager = Identity(identity_type="human", status="active", display_label="Manager")
        delegate = Identity(identity_type="human", status="active", display_label="Delegate")
        approver = Identity(identity_type="human", status="active", display_label="Approver")
        target = Identity(identity_type="human", status="active", display_label="Target")
        db.add_all([manager, delegate, approver, target])
        db.flush()

        manager_member = OrganizationMembership(
            identity_id=manager.id, organization_id=org.id, status="active"
        )
        delegate_member = OrganizationMembership(
            identity_id=delegate.id, organization_id=org.id, status="active"
        )
        approver_member = OrganizationMembership(
            identity_id=approver.id, organization_id=org.id, status="active"
        )
        target_member = OrganizationMembership(
            identity_id=target.id, organization_id=org.id, status="active"
        )
        db.add_all([manager_member, delegate_member, approver_member, target_member])
        db.flush()

        codes = [
            "orders.view", "orders.delete", "access.roles.assign",
            "access.delegations.create", "access.delegations.approve",
        ]
        permissions = {}
        for code in codes:
            permission = db.scalar(select(Permission).where(Permission.code == code))
            if permission is None:
                permission = Permission(code=code, title=code)
                db.add(permission)
            permissions[code] = permission
        db.flush()
        manager_role = Role(code="auth-manager-" + uid()[:8], title="Test Manager")
        approver_role = Role(code="auth-approver-" + uid()[:8], title="Test Approver")
        target_role = Role(code="auth-viewer-" + uid()[:8], title="Test Viewer")
        escalation_role = Role(code="auth-escalation-" + uid()[:8], title="Test Escalation")
        db.add_all([manager_role, approver_role, target_role, escalation_role])
        db.flush()
        db.add_all([
            RolePermission(role_id=manager_role.id, permission_id=permissions["orders.view"].id),
            RolePermission(role_id=manager_role.id, permission_id=permissions["access.roles.assign"].id),
            RolePermission(role_id=manager_role.id, permission_id=permissions["access.delegations.create"].id),
            RolePermission(role_id=approver_role.id, permission_id=permissions["access.delegations.approve"].id),
            RolePermission(role_id=target_role.id, permission_id=permissions["orders.view"].id),
            RolePermission(role_id=escalation_role.id, permission_id=permissions["orders.delete"].id),
        ])
        db.add_all([
            MembershipRoleAssignment(
                membership_id=manager_member.id, role_id=manager_role.id,
                scope_type="branch", branch_id=branch_a.id, status="active",
            ),
            MembershipRoleAssignment(
                membership_id=approver_member.id, role_id=approver_role.id,
                scope_type="branch", branch_id=branch_a.id, status="active",
            ),
        ])
        db.flush()

        assert evaluate_access(
            db, identity_id=manager.id, organization_id=org.id,
            permission_code="orders.view", branch_id=branch_a.id, audit=False,
        ).allowed
        assert not evaluate_access(
            db, identity_id=manager.id, organization_id=org.id,
            permission_code="orders.view", branch_id=branch_b.id, audit=False,
        ).allowed
        assert not evaluate_access(
            db, identity_id=manager.id, organization_id=org.id,
            permission_code="orders.view", branch_id=None, audit=False,
        ).allowed
        empty_branch = evaluate_access(
            db, identity_id=manager.id, organization_id=org.id,
            permission_code="orders.view", branch_id="", audit=False,
        )
        assert not empty_branch.allowed and empty_branch.reason == "branch_scope_invalid"

        assign_role(
            db, actor_identity_id=manager.id, membership_id=target_member.id,
            role_id=target_role.id, scope_type="branch", branch_id=branch_a.id,
        )
        try:
            assign_role(
                db, actor_identity_id=manager.id, membership_id=target_member.id,
                role_id=escalation_role.id, scope_type="branch", branch_id=branch_a.id,
            )
        except AccessControlError:
            pass
        else:
            raise AssertionError("Privilege escalation through role assignment was not blocked")

        policy = AccessPolicy(
            organization_id=org.id, policy_code="deny-orders-view",
            title="Deny order viewing", status="active", version=1, priority=1,
        )
        db.add(policy)
        db.flush()
        db.add(AccessPolicyRule(
            policy_id=policy.id, permission_id=permissions["orders.view"].id,
            resource_pattern="orders", action_pattern="view", effect="deny",
            condition_json={"branch_id": branch_a.id}, priority=1,
        ))
        db.flush()
        assert not evaluate_access(
            db, identity_id=manager.id, organization_id=org.id,
            permission_code="orders.view", branch_id=branch_a.id, audit=False,
        ).allowed
        policy.status = "disabled"
        db.flush()

        now = datetime.now(timezone.utc)
        delegation = create_delegation(
            db, delegator_identity_id=manager.id,
            delegate_membership_id=delegate_member.id,
            permission_codes=["orders.view"], scope_type="branch",
            branch_id=branch_a.id, valid_from=now - timedelta(minutes=1),
            valid_until=now + timedelta(hours=1), reason="temporary cover",
        )
        assert delegation.status == "pending"
        approve_delegation(
            db, delegation_id=delegation.id, approver_identity_id=approver.id,
        )
        assert delegation.status == "active"
        delegated_decision = evaluate_access(
            db, identity_id=delegate.id, organization_id=org.id,
            permission_code="orders.view", branch_id=branch_a.id, audit=False,
        )
        assert delegated_decision.allowed, (
            f"expected branch delegation grant, got {delegated_decision.reason}; "
            f"delegation_status={delegation.status}, approved_at={delegation.approved_at}, "
            f"scope={delegation.scope_type}/{delegation.branch_id}"
        )
        assert not evaluate_access(
            db, identity_id=delegate.id, organization_id=org.id,
            permission_code="orders.view", branch_id=branch_b.id, audit=False,
        ).allowed
        assert not evaluate_access(
            db, identity_id=delegate.id, organization_id=org.id,
            permission_code="orders.view", branch_id=None, audit=False,
        ).allowed

        print("SANA access-control PostgreSQL verification: PASS")
    finally:
        db.rollback()
        db.close()


if __name__ == "__main__":
    main()
