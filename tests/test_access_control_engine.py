"""Behavioral contracts for the fail-closed SANA authorization engine."""
from datetime import datetime, timezone, timedelta

from sana_core.access_control import (
    _condition_matches, _scope_matches, _is_active_at,
)


def test_branch_role_never_grants_organization_wide_access():
    assert _scope_matches("organization", None, None)
    assert _scope_matches("organization", None, "branch-a")
    assert _scope_matches("branch", "branch-a", "branch-a")
    assert not _scope_matches("branch", "branch-a", None)
    assert not _scope_matches("branch", "branch-a", "branch-b")


def test_policy_conditions_support_safe_comparisons():
    ctx = {"branch_id": "b-1", "amount_minor": 1250, "is_owner": False}
    assert _condition_matches({"branch_id": "b-1"}, ctx)
    assert _condition_matches({"amount_minor": {"$gte": 1000, "$lte": 2000}}, ctx)
    assert _condition_matches({"is_owner": {"$eq": False}}, ctx)
    assert not _condition_matches({"branch_id": "b-2"}, ctx)


def test_policy_conditions_fail_closed_for_unknown_fields_and_operators():
    ctx = {"branch_id": "b-1"}
    assert not _condition_matches({"untrusted_expression": "anything"}, ctx)
    assert not _condition_matches({"branch_id": {"$eval": "true"}}, ctx)
    assert not _condition_matches(["not", "an", "object"], ctx)


def test_policy_membership_operator_handles_lists():
    ctx = {"resource_type": "invoice"}
    assert _condition_matches({"resource_type": {"$in": ["invoice", "order"]}}, ctx)
    assert not _condition_matches({"resource_type": {"$not_in": ["invoice"]}}, ctx)


def test_role_assignment_validity_is_time_bounded():
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)

    class Assignment:
        status = "active"
        valid_from = now - timedelta(days=1)
        valid_until = now + timedelta(days=1)

    assert _is_active_at(Assignment(), now)
    Assignment.valid_from = now + timedelta(seconds=1)
    assert not _is_active_at(Assignment(), now)
    Assignment.valid_from = None
    Assignment.valid_until = now - timedelta(seconds=1)
    assert not _is_active_at(Assignment(), now)
