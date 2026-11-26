from sana_core.user_admin import UserAdminError, role_permissions_are_assignable


def test_role_cannot_delegate_permissions_actor_does_not_hold():
    assert role_permissions_are_assignable({"reports.view"}, {"reports.view", "users.manage"})
    assert not role_permissions_are_assignable({"reports.view", "finance.post"}, {"reports.view", "users.manage"})


def test_owner_role_permissions_are_not_implicitly_granted():
    assert not role_permissions_are_assignable({"users.manage", "system.superuser"}, {"users.manage"})


def test_user_admin_error_is_validation_error():
    assert issubclass(UserAdminError, ValueError)
