"""OTP brute-force guard: wrong guesses are capped per issued code, the code is
burned once the cap is hit, generation is cryptographically secure, and comparison
is constant-time. Pure-unit: no app/DB fixtures needed."""
from __future__ import annotations

import pytest

from app.core.otp_cache import OTPCache
from app.core.otp_utils import generate_otp
from app.core.settings import settings

TENANT = "ORG-201"
EMAIL = "brute@example.com"


@pytest.fixture()
def cache():
    return OTPCache()


@pytest.fixture()
def cap3(monkeypatch):
    """Pin the attempt cap so the test is independent of the deployed value."""
    monkeypatch.setattr(settings, "OTP_MAX_ATTEMPTS", 3)
    return 3


# ---------------------------------------------------------------- generation
def test_generate_otp_is_six_digits_in_range():
    for _ in range(2000):
        code = generate_otp()
        assert len(code) == 6 and code.isdigit()
        assert 100000 <= int(code) <= 999999


def test_generate_otp_uses_secrets(monkeypatch):
    """generate_otp must draw from `secrets`, never the predictable `random`."""
    import app.core.otp_utils as otp_utils

    monkeypatch.setattr(otp_utils.secrets, "randbelow", lambda n: 0)
    assert otp_utils.generate_otp() == "100000"


# ---------------------------------------------------------------- attempt cap
def test_correct_otp_still_verifies(cache):
    cache.store_otp(EMAIL, "login", "123456", tenant_id=TENANT)
    assert cache.verify_otp(EMAIL, "123456", "login", tenant_id=TENANT) is True
    # One-time use: the code is gone after success.
    assert cache.verify_otp(EMAIL, "123456", "login", tenant_id=TENANT) is False


def test_otp_burned_after_max_attempts(cache, cap3):
    cache.store_otp(EMAIL, "login", "123456", tenant_id=TENANT)
    for _ in range(cap3):
        assert cache.verify_otp(EMAIL, "000000", "login", tenant_id=TENANT) is False
    # Cap reached: even the *correct* code no longer works — must re-request.
    assert cache.verify_otp(EMAIL, "123456", "login", tenant_id=TENANT) is False
    assert cache.get_otp(EMAIL, "login", tenant_id=TENANT) is None


def test_attempts_below_cap_do_not_block_correct_code(cache, cap3):
    cache.store_otp(EMAIL, "login", "123456", tenant_id=TENANT)
    assert cache.verify_otp(EMAIL, "000000", "login", tenant_id=TENANT) is False
    assert cache.verify_otp(EMAIL, "111111", "login", tenant_id=TENANT) is False
    # Still one try left, and the real code is accepted.
    assert cache.verify_otp(EMAIL, "123456", "login", tenant_id=TENANT) is True


def test_reissuing_resets_the_counter(cache, cap3):
    cache.store_otp(EMAIL, "login", "123456", tenant_id=TENANT)
    for _ in range(cap3):
        cache.verify_otp(EMAIL, "000000", "login", tenant_id=TENANT)
    assert cache.get_otp(EMAIL, "login", tenant_id=TENANT) is None
    # A fresh code starts with a clean attempt budget.
    cache.store_otp(EMAIL, "login", "654321", tenant_id=TENANT)
    assert cache.verify_otp(EMAIL, "000000", "login", tenant_id=TENANT) is False
    assert cache.verify_otp(EMAIL, "654321", "login", tenant_id=TENANT) is True


def test_any_purpose_also_caps_attempts(cache, cap3):
    cache.store_otp(EMAIL, "password_reset", "246810", tenant_id=TENANT)
    for _ in range(cap3):
        ok, _, _ = cache.verify_otp_any_purpose(EMAIL, "999999", tenant_id=TENANT)
        assert ok is False
    ok, purpose, _ = cache.verify_otp_any_purpose(EMAIL, "246810", tenant_id=TENANT)
    assert ok is False and purpose is None


def test_any_purpose_returns_purpose_on_match(cache):
    cache.store_otp(EMAIL, "register", "135790", user_data={"email": EMAIL}, tenant_id=TENANT)
    ok, purpose, user_data = cache.verify_otp_any_purpose(EMAIL, "135790", tenant_id=TENANT)
    assert ok is True and purpose == "register" and user_data == {"email": EMAIL}


def test_cap_setting_defaults_to_five():
    from app.core.settings import Settings

    assert Settings.model_fields["OTP_MAX_ATTEMPTS"].default == 5
