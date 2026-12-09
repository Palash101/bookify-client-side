"""Phase 3: token revocation (logout).

A token can be revoked so it stops being accepted before it expires. The
denylist lives in Redis and fails OPEN: if Redis is unavailable the token is
still accepted, so a Redis outage never logs the whole member base out.
"""
import time

from app.core import security as S


class _FakeRedis:
    def __init__(self):
        self.store = {}

    def setex(self, key, ttl, value):
        self.store[key] = (value, time.time() + ttl)

    def exists(self, key):
        item = self.store.get(key)
        if not item:
            return 0
        if item[1] < time.time():
            del self.store[key]
            return 0
        return 1


def _use_fake_redis(monkeypatch):
    fake = _FakeRedis()
    monkeypatch.setattr(S, "_revocation_redis", lambda: fake)
    return fake


def test_access_token_carries_jti_and_iat():
    payload = S.verify_token(S.create_access_token({"sub": "u1"}))
    assert payload.get("jti")
    assert payload.get("iat")


def test_revoked_access_token_is_rejected(monkeypatch):
    _use_fake_redis(monkeypatch)
    tok = S.create_access_token({"sub": "u1"})
    assert S.verify_access_token(tok) is not None
    assert S.revoke_token(tok) is True
    assert S.verify_access_token(tok) is None


def test_revoking_one_token_leaves_others_valid(monkeypatch):
    _use_fake_redis(monkeypatch)
    tok1 = S.create_access_token({"sub": "u1"})
    tok2 = S.create_access_token({"sub": "u2"})
    S.revoke_token(tok1)
    assert S.verify_access_token(tok1) is None
    assert S.verify_access_token(tok2) is not None


def test_revoked_refresh_token_is_rejected(monkeypatch):
    _use_fake_redis(monkeypatch)
    rt = S.create_refresh_token({"sub": "u1"})
    assert S.verify_refresh_token(rt) is not None
    S.revoke_token(rt)
    assert S.verify_refresh_token(rt) is None


def test_fail_open_when_redis_unavailable(monkeypatch):
    # No Redis handle -> revocation cannot be checked; valid tokens still pass.
    monkeypatch.setattr(S, "_revocation_redis", lambda: None)
    tok = S.create_access_token({"sub": "u1"})
    assert S.revoke_token(tok) is False  # could not record
    assert S.verify_access_token(tok) is not None  # still accepted (fail open)
