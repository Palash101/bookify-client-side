"""OTP store: brute-force cap, CSPRNG generation, constant-time compare, and the
Redis-primary / user_tokens-fallback routing (register fails closed when Redis is
down). The Redis backend is exercised against an in-test fake cache; the DB
backend test skips unless a Postgres master DB with user_tokens is reachable."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from app.core import otp_cache as otp_module
from app.core.otp_cache import OTPCache, OTPStoreUnavailable, RedisOTPStore
from app.core.otp_utils import generate_otp
from app.core.settings import settings

TENANT = "ORG-201"
EMAIL = "brute@example.com"


# --------------------------------------------------------------------------- #
# Fakes
# --------------------------------------------------------------------------- #
class FakeCache:
    """Minimal stand-in for app.core.redis.cache.cache (JSON round-trip, no TTL)."""

    def __init__(self):
        self.store = {}

    def get(self, key, model=None):
        raw = self.store.get(key)
        return json.loads(raw) if raw is not None else None

    def set(self, key, value, ttl=None):
        self.store[key] = json.dumps(value)
        return True

    def delete(self, *keys):
        return sum(1 for k in keys if self.store.pop(k, None) is not None)

    def delete_prefix(self, prefix):
        for k in [k for k in self.store if k.startswith(prefix)]:
            del self.store[k]


class RecordingStore:
    """Fake backend for facade routing tests."""

    def __init__(self, available=True):
        self._available = available
        self.stored = []

    def available(self):
        return self._available

    def store(self, email, purpose, otp_code, expiry_minutes, user_data, tenant_id, user_id=None):
        self.stored.append({"purpose": purpose, "tenant_id": tenant_id, "user_id": user_id})

    def verify_any(self, email, otp_code, tenant_id):
        return False, None, None

    def verify_one(self, email, otp_code, purpose, tenant_id):
        return False

    def get(self, email, purpose, tenant_id):
        return None

    def remove(self, email, purpose, tenant_id):
        pass


@pytest.fixture()
def fake_cache():
    return FakeCache()


@pytest.fixture()
def redis_store(fake_cache):
    return RedisOTPStore(cache=fake_cache)


@pytest.fixture()
def cap3(monkeypatch):
    monkeypatch.setattr(settings, "OTP_MAX_ATTEMPTS", 3)
    return 3


# --------------------------------------------------------------------------- #
# Generation
# --------------------------------------------------------------------------- #
def test_generate_otp_is_six_digits_in_range():
    for _ in range(2000):
        code = generate_otp()
        assert len(code) == 6 and code.isdigit()
        assert 100000 <= int(code) <= 999999


def test_generate_otp_uses_secrets(monkeypatch):
    import app.core.otp_utils as otp_utils

    monkeypatch.setattr(otp_utils.secrets, "randbelow", lambda n: 0)
    assert otp_utils.generate_otp() == "100000"


# --------------------------------------------------------------------------- #
# Redis backend: attempt cap + verification
# --------------------------------------------------------------------------- #
def test_correct_otp_verifies_and_is_single_use(redis_store):
    redis_store.store(EMAIL, "login", "123456", 10, None, TENANT)
    ok, purpose, _ = redis_store.verify_any(EMAIL, "123456", TENANT)
    assert ok is True and purpose == "login"
    ok2, _, _ = redis_store.verify_any(EMAIL, "123456", TENANT)
    assert ok2 is False


def test_otp_burned_after_max_attempts(redis_store, cap3):
    redis_store.store(EMAIL, "login", "123456", 10, None, TENANT)
    for _ in range(cap3):
        assert redis_store.verify_any(EMAIL, "000000", TENANT)[0] is False
    # Cap reached: even the correct code no longer works.
    assert redis_store.verify_any(EMAIL, "123456", TENANT)[0] is False
    assert redis_store.get(EMAIL, "login", TENANT) is None


def test_attempts_below_cap_keep_the_code(redis_store, cap3):
    redis_store.store(EMAIL, "login", "123456", 10, None, TENANT)
    assert redis_store.verify_one(EMAIL, "000000", "login", TENANT) is False
    assert redis_store.verify_one(EMAIL, "123456", "login", TENANT) is True


def test_reissue_resets_attempts(redis_store, cap3):
    redis_store.store(EMAIL, "login", "123456", 10, None, TENANT)
    for _ in range(cap3):
        redis_store.verify_one(EMAIL, "000000", "login", TENANT)
    assert redis_store.get(EMAIL, "login", TENANT) is None
    redis_store.store(EMAIL, "login", "654321", 10, None, TENANT)
    assert redis_store.verify_one(EMAIL, "000000", "login", TENANT) is False
    assert redis_store.verify_one(EMAIL, "654321", "login", TENANT) is True


def test_expired_code_is_rejected(redis_store, fake_cache):
    redis_store.store(EMAIL, "login", "123456", 10, None, TENANT)
    # Force expiry in the stored entry.
    key = redis_store._key(EMAIL, "login", TENANT)
    entry = json.loads(fake_cache.store[key])
    entry["expires_at"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    fake_cache.store[key] = json.dumps(entry)
    assert redis_store.verify_any(EMAIL, "123456", TENANT)[0] is False


def test_register_otp_carries_user_data(redis_store):
    redis_store.store(EMAIL, "register", "135790", 10, {"email": EMAIL}, TENANT)
    ok, purpose, user_data = redis_store.verify_any(EMAIL, "135790", TENANT)
    assert ok is True and purpose == "register" and user_data == {"email": EMAIL}


# --------------------------------------------------------------------------- #
# Facade routing + register fail-closed
# --------------------------------------------------------------------------- #
def test_facade_uses_redis_when_available():
    cache = OTPCache()
    cache.redis_store = RecordingStore(available=True)
    cache.db_store = RecordingStore(available=True)
    cache.store_otp(EMAIL, "login", "111111", tenant_id=TENANT, user_id="u1")
    assert len(cache.redis_store.stored) == 1 and cache.db_store.stored == []


def test_facade_falls_back_to_db_for_login_when_redis_down():
    cache = OTPCache()
    cache.redis_store = RecordingStore(available=False)
    cache.db_store = RecordingStore(available=True)
    cache.store_otp(EMAIL, "password_reset", "222222", tenant_id=TENANT, user_id="u1")
    assert cache.db_store.stored[0]["purpose"] == "password_reset"


def test_facade_register_fails_closed_when_redis_down():
    cache = OTPCache()
    cache.redis_store = RecordingStore(available=False)
    cache.db_store = RecordingStore(available=True)
    with pytest.raises(OTPStoreUnavailable):
        cache.store_otp(EMAIL, "register", "333333", tenant_id=TENANT, user_data={"email": EMAIL})
    assert cache.db_store.stored == []  # nothing persisted for register


def test_cap_setting_defaults_to_five():
    from app.core.settings import Settings

    assert Settings.model_fields["OTP_MAX_ATTEMPTS"].default == 5


# --------------------------------------------------------------------------- #
# DB fallback (skips without a reachable Postgres master DB holding user_tokens)
# --------------------------------------------------------------------------- #
def test_db_fallback_cap_and_verify(cap3):
    from app.core.otp_cache import UserTokenOTPStore

    db_store = UserTokenOTPStore()
    try:
        db_store.store(EMAIL, "login", "123456", 10, None, TENANT, user_id="00000000-0000-0000-0000-000000000001")
    except OTPStoreUnavailable:
        pytest.skip("No reachable master DB with user_tokens for the DB fallback test")

    try:
        for _ in range(cap3):
            assert db_store.verify_one(EMAIL, "000000", "login", TENANT) is False
        assert db_store.verify_one(EMAIL, "123456", "login", TENANT) is False  # burned
    finally:
        db_store.remove(EMAIL, "login", TENANT)
