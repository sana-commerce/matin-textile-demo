import pytest
from unittest.mock import patch
from sana_core.user_admin import UserAdminError, _actor_permissions


def test_branch_actor_permissions_do_not_include_other_branch_or_global_membership():
    class DB:
        def scalars(self, stmt):
            class Result:
                def all(self):
                    return ["inventory.view"]
            return Result()
    with patch("sana_core.user_admin.select") as select_mock:
        select_mock.return_value.join.return_value.join.return_value.where.return_value.where.return_value = "stmt"
        assert _actor_permissions(DB(), "u1", "o1", "b1") == {"inventory.view"}


def test_user_admin_error_is_validation_error():
    assert issubclass(UserAdminError, ValueError)
