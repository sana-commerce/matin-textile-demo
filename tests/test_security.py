from types import SimpleNamespace
import pytest
from sana_core import security

def test_password_hash_round_trip(monkeypatch):
    monkeypatch.setattr(security, "settings", lambda: SimpleNamespace(password_iterations=300_000))
    encoded = security.hash_password("Correct-Horse-Battery-42")
    assert encoded.startswith("pbkdf2_sha256$")
    assert security.verify_password("Correct-Horse-Battery-42", encoded)
    assert not security.verify_password("incorrect-password", encoded)

def test_password_minimum_length(monkeypatch):
    monkeypatch.setattr(security, "settings", lambda: SimpleNamespace(password_iterations=300_000))
    with pytest.raises(ValueError):
        security.hash_password("short")
