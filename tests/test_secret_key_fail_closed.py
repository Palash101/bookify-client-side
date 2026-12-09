"""Phase 1 — SECRET_KEY fails closed outside development.

Settings._enforce_secret_key() refuses to boot a deployed environment whose
SECRET_KEY is missing or set to the public built-in default, while development
boots with a clearly-insecure fallback.
"""
import pytest

from app.core.settings import Settings

INSECURE_DEFAULT = "fitnez-qr-shared-secret-2026-9xK7pL2vQm8Rt4Yn3Hz1Ab6Wu5Cs9Df"

# Minimal non-security env so unrelated required fields don't mask the test.
_BASE_ENV = {
    "DB_HOST": "localhost",
    "DB_PORT": "5432",
    "DB_NAME": "db",
    "DB_USER": "u",
    "DB_PASSWORD": "p",
    "DB_HOST_MASTER": "localhost",
    "DB_NAME_MASTER": "m",
}


def _env(monkeypatch, **values):
    for key in ("ENVIRONMENT", "MODE", "SECRET_KEY"):
        monkeypatch.delenv(key, raising=False)
    for key, value in {**_BASE_ENV, **values}.items():
        monkeypatch.setenv(key, value)


def test_prod_without_secret_refuses_to_boot(monkeypatch):
    _env(monkeypatch, ENVIRONMENT="production")
    with pytest.raises(Exception):
        Settings()


def test_prod_with_public_default_refuses_to_boot(monkeypatch):
    _env(monkeypatch, ENVIRONMENT="production", SECRET_KEY=INSECURE_DEFAULT)
    with pytest.raises(Exception):
        Settings()


def test_prod_with_real_secret_boots(monkeypatch):
    _env(monkeypatch, ENVIRONMENT="production", SECRET_KEY="a-strong-unique-value")
    assert Settings().SECRET_KEY == "a-strong-unique-value"


def test_staging_without_secret_refuses_to_boot(monkeypatch):
    _env(monkeypatch, ENVIRONMENT="staging")
    with pytest.raises(Exception):
        Settings()


def test_development_boots_with_insecure_fallback(monkeypatch):
    _env(monkeypatch, ENVIRONMENT="development")
    settings = Settings()
    assert settings.SECRET_KEY  # non-empty
    assert settings.SECRET_KEY != INSECURE_DEFAULT
