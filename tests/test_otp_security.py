"""
OTP hardening: secure codes, a wrong-guess limit, shared (Redis) storage, and rate
limits on the public auth endpoints.
"""
from __future__ import annotations

import uuid

import pytest

from app.core import rate_limit
from app.core.otp_cache import OTPCache
from app.core.otp_utils import generate_otp
from app.core.redis.client import get_redis_client
from app.core.settings import settings
from app.services.event_publish_service import EventPublishService, PublishedEvent

PASSWORD = "Pytest@12345"
TENANT = "ORG-TEST"


@pytest.fixture(autouse=True)
def no_publish(monkeypatch):
    sent = []

    async def fake_publish(*, tenant_id, event_type, data, ordering_key=None):
        sent.append({"event_type": event_type, "data": data})
        return PublishedEvent(event_id="e", message_id="m", event_type=event_type, tenant_id=str(tenant_id))

    monkeypatch.setattr(EventPublishService, "publish", staticmethod(fake_publish))
    return sent


def _email() -> str:
    return f"pytest-otp-{uuid.uuid4().hex[:10]}@example.com"


def _wrong(code: str) -> str:
    return "000000" if code != "000000" else "111111"


# ------------------------------------------------------------------ codes


def test_codes_are_six_digits():
    codes = {generate_otp() for _ in range(200)}
    assert all(len(c) == 6 and c.isdigit() and c[0] != "0" for c in codes)
    assert len(codes) > 150


@pytest.fixture(params=["redis", "memory"])
def store(request, monkeypatch):
    if request.param == "memory":
        monkeypatch.setattr("app.core.otp_cache.get_redis_client", lambda: None)
    elif get_redis_client() is None:
        pytest.skip("Redis not available")
    return OTPCache()


def test_correct_code_works_once(store):
    email = _email()
    store.store_otp(email, "login", "123456", tenant_id=TENANT)
    assert store.verify_otp_any_purpose(email, "123456", tenant_id=TENANT)[:2] == (True, "login")
    assert store.verify_otp_any_purpose(email, "123456", tenant_id=TENANT)[0] is False


def test_code_locked_after_max_wrong_guesses(store):
    email = _email()
    store.store_otp(email, "password_reset", "654321", tenant_id=TENANT)
    for _ in range(settings.OTP_MAX_ATTEMPTS):
        assert store.verify_otp_any_purpose(email, "000000", tenant_id=TENANT)[0] is False
    # The right code no longer works: a new one has to be requested.
    assert store.verify_otp_any_purpose(email, "654321", tenant_id=TENANT)[0] is False
    assert store.get_otp(email, "password_reset", tenant_id=TENANT) is None


def test_fewer_wrong_guesses_still_allow_the_code(store):
    email = _email()
    store.store_otp(email, "login", "222333", tenant_id=TENANT)
    for _ in range(settings.OTP_MAX_ATTEMPTS - 1):
        store.verify_otp_any_purpose(email, "000000", tenant_id=TENANT)
    assert store.verify_otp_any_purpose(email, "222333", tenant_id=TENANT)[0] is True


def test_new_code_resets_the_count(store):
    email = _email()
    store.store_otp(email, "login", "111222", tenant_id=TENANT)
    for _ in range(settings.OTP_MAX_ATTEMPTS - 1):
        store.verify_otp_any_purpose(email, "000000", tenant_id=TENANT)
    store.store_otp(email, "login", "333444", tenant_id=TENANT)  # resend
    for _ in range(settings.OTP_MAX_ATTEMPTS - 1):
        store.verify_otp_any_purpose(email, "000000", tenant_id=TENANT)
    assert store.verify_otp_any_purpose(email, "333444", tenant_id=TENANT)[0] is True


def test_codes_are_per_gym_and_keep_registration_data(store):
    email = _email()
    store.store_otp(email, "register", "777888", user_data={"first_name": "Py"}, tenant_id=TENANT)
    assert store.verify_otp_any_purpose(email, "777888", tenant_id="ORG-OTHER")[0] is False
    assert store.get_otp(email, "register", tenant_id=TENANT)["user_data"] == {"first_name": "Py"}
    ok, purpose, data = store.verify_otp_any_purpose(email, "777888", tenant_id=TENANT)
    assert (ok, purpose, data) == (True, "register", {"first_name": "Py"})


def test_redis_codes_are_shared_between_instances():
    if get_redis_client() is None:
        pytest.skip("Redis not available")
    email = _email()
    OTPCache().store_otp(email, "login", "909090", tenant_id=TENANT)
    # Another Cloud Run instance = another process with its own OTPCache.
    assert OTPCache().verify_otp_any_purpose(email, "909090", tenant_id=TENANT)[0] is True


# ------------------------------------------------------- through the API


def test_forgot_password_code_cannot_be_brute_forced(client, factory, no_publish):
    user = factory.user(password=PASSWORD)
    r = client.post("/api/v1/client/auth/forgot-password", json={"email": user["email"]})
    assert r.status_code == 200, r.text
    token = r.json()["token"]
    code = no_publish[-1]["data"]["otp"]
    auth = {"Authorization": f"Bearer {token}"}
    body = {"new_password": "Newpass@12345", "confirm_password": "Newpass@12345"}

    for _ in range(settings.OTP_MAX_ATTEMPTS):
        r = client.post("/api/v1/client/auth/reset-password", headers=auth, json={**body, "otp": _wrong(code)})
        assert r.status_code == 400
    r = client.post("/api/v1/client/auth/reset-password", headers=auth, json={**body, "otp": code})
    assert r.status_code == 400  # locked: the real code no longer works


@pytest.fixture()
def limits_on(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_RATE_LIMIT_ENABLED", True)
    rate_limit.reset_memory()
    yield
    rate_limit.reset_memory()


def _ip() -> str:
    return f"10.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250}"


def test_login_limited_per_email(client, factory, limits_on, monkeypatch):
    monkeypatch.setattr(settings, "AUTH_RATE_LIMIT_PER_EMAIL", 3)
    user = factory.user(password=PASSWORD)
    for i in range(3):
        # A different IP each time: the email limit alone must stop it.
        r = client.post(
            "/api/v1/client/auth/login",
            headers={"X-Forwarded-For": _ip()},
            json={"email": user["email"], "password": "wrong"},
        )
        assert r.status_code != 429, i
    r = client.post(
        "/api/v1/client/auth/login",
        headers={"X-Forwarded-For": _ip()},
        json={"email": user["email"], "password": PASSWORD},
    )
    assert r.status_code == 429
    assert int(r.headers["Retry-After"]) > 0


def test_verify_limited_per_ip(client, limits_on, monkeypatch):
    monkeypatch.setattr(settings, "AUTH_RATE_LIMIT_PER_IP", 2)
    ip = _ip()
    statuses = [
        client.post(
            "/api/v1/client/auth/verify-otp",
            headers={"X-Forwarded-For": ip, "Authorization": "Bearer nope"},
            json={"otp": "123456"},
        ).status_code
        for _ in range(3)
    ]
    assert statuses[:2] != [429, 429] and statuses[2] == 429


def test_client_ip_uses_the_proxy_added_entry(monkeypatch):
    from starlette.requests import Request

    def req(xff):
        headers = [(b"x-forwarded-for", xff.encode())] if xff else []
        return Request({"type": "http", "headers": headers, "client": ("169.254.1.1", 1)})

    monkeypatch.setattr(settings, "TRUSTED_PROXY_HOPS", 1)
    # A client can send its own X-Forwarded-For; Cloud Run appends the real IP.
    assert rate_limit.client_ip(req("6.6.6.6, 203.0.113.9")) == "203.0.113.9"
    assert rate_limit.client_ip(req("")) == "169.254.1.1"
    monkeypatch.setattr(settings, "TRUSTED_PROXY_HOPS", 2)
    assert rate_limit.client_ip(req("6.6.6.6, 203.0.113.9, 35.1.1.1")) == "203.0.113.9"


def test_deactivated_account_gets_401(client, factory):
    """A deleted account's still-valid access token ends the session (apps sign out)."""
    user = factory.user(password=PASSWORD)
    r = client.post("/api/v1/client/auth/delete-account", headers=user["auth"], json={"reason": "pytest"})
    assert r.status_code == 200, r.text
    r = client.get("/api/v1/client/auth/me", headers=user["auth"])
    assert r.status_code == 401
    assert r.headers.get("WWW-Authenticate") == "Bearer"
