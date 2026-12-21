from __future__ import annotations

import pytest

from app.core.config import get_settings
from app.core.security import hash_password, needs_rehash, verify_password


def test_production_requires_a_secret_key(monkeypatch):
    monkeypatch.setenv("CURIO_ENV", "production")
    monkeypatch.setenv("CURIO_SECRET_KEY", "")
    get_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError):
            get_settings()
        monkeypatch.setenv("CURIO_SECRET_KEY", "a-long-random-production-secret")
        settings = get_settings()
        assert settings.secure_cookies is True
        assert settings.debug is False
    finally:
        get_settings.cache_clear()


def test_password_hash_round_trip():
    stored = hash_password("Secret123")
    assert stored.startswith("pbkdf2_sha256$")
    assert verify_password("Secret123", stored)
    assert not verify_password("secret123", stored)
    assert not needs_rehash(stored)


def test_password_hashes_are_salted():
    assert hash_password("Same123") != hash_password("Same123")


def test_verify_rejects_malformed_hash():
    assert not verify_password("anything", "not-a-hash")
