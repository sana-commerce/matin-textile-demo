"""Metadata contract tests for canonical identity and security foundations."""
from sana_core.models import Base
import sana_core.party_models  # noqa: F401
import sana_core.identity_core_models  # noqa: F401


def test_identity_security_tables_are_registered():
    expected = {
        "identities", "identity_user_account_links", "identity_party_links",
        "identity_verifications", "identity_authenticators",
        "identity_recovery_methods", "registered_devices",
        "identity_security_events",
    }
    assert expected.issubset(set(Base.metadata.tables))


def test_identity_is_separate_from_user_and_party():
    tables = Base.metadata.tables
    assert "users" in tables and "parties" in tables and "identities" in tables
    assert "password_hash" not in tables["identities"].columns
    assert "user_id" not in tables["identities"].columns
    links = tables["identity_user_account_links"]
    assert {fk.target_fullname for fk in links.foreign_keys} == {"identities.id", "users.id"}
    party_links = tables["identity_party_links"]
    assert {fk.target_fullname for fk in party_links.foreign_keys} == {"identities.id", "parties.id"}


def test_verification_never_stores_plain_challenge():
    table = Base.metadata.tables["identity_verifications"]
    assert "challenge_hash" in table.columns
    assert "challenge_code" not in table.columns
    assert "destination_fingerprint" in table.columns


def test_device_and_authenticator_lifecycle_constraints():
    devices = Base.metadata.tables["registered_devices"]
    auth = Base.metadata.tables["identity_authenticators"]
    assert any(c.name == "uq_identity_device_fingerprint" for c in devices.constraints)
    assert any(c.name == "ck_identity_authenticator_status" for c in auth.constraints)
