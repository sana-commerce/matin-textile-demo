import pytest

from sana_admin_bootstrap import validate_bootstrap_credentials


def test_bootstrap_credentials_accept_valid_values():
    assert validate_bootstrap_credentials("owner1", "Long-Strong-Password-2026", "Long-Strong-Password-2026") is None


@pytest.mark.parametrize("username,password,confirmation", [
    ("ab", "Long-Strong-Password-2026", "Long-Strong-Password-2026"),
    ("owner name", "Long-Strong-Password-2026", "Long-Strong-Password-2026"),
    ("owner1", "short", "short"),
    ("owner1", "Long-Strong-Password-2026", "Different-Password-2026"),
])
def test_bootstrap_credentials_reject_invalid_values(username, password, confirmation):
    with pytest.raises(ValueError):
        validate_bootstrap_credentials(username, password, confirmation)
