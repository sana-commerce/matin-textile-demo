"""Contract tests for scoped organization RBAC and policy metadata."""
from sana_core.models import Base
import sana_core.party_models  # noqa: F401
import sana_core.identity_core_models  # noqa: F401
import sana_core.access_control_models  # noqa: F401


def test_access_control_tables_registered():
    expected = {
        "organization_memberships", "membership_role_assignments",
        "access_policies", "access_policy_rules", "identity_delegations",
        "delegation_permissions", "access_audit_logs",
    }
    assert expected.issubset(set(Base.metadata.tables))


def test_membership_roles_are_scoped_and_time_bounded():
    assignment = Base.metadata.tables["membership_role_assignments"]
    assert {"membership_id", "role_id", "scope_type", "branch_id", "valid_from", "valid_until"}.issubset(assignment.columns.keys())
    names = {c.name for c in assignment.constraints}
    assert "ck_membership_role_branch_scope" in names
    assert "ck_membership_role_validity" in names


def test_policy_rules_support_explicit_deny_and_conditions():
    rule = Base.metadata.tables["access_policy_rules"]
    assert "condition_json" in rule.columns
    assert "effect" in rule.columns
    assert any(c.name == "ck_access_policy_rule_effect" for c in rule.constraints)


def test_delegation_is_limited_and_auditable():
    delegation = Base.metadata.tables["identity_delegations"]
    assert {"delegator_identity_id", "delegate_identity_id", "valid_from", "valid_until", "approved_by_identity_id"}.issubset(delegation.columns.keys())
    assert any(c.name == "ck_delegation_not_self" for c in delegation.constraints)
    assert "access_audit_logs" in Base.metadata.tables
