"""
OTP store for the login / register / password-reset codes.

Codes live in Redis, so every Cloud Run instance sees the same codes and a restart
doesn't lose them. When Redis is disabled or unreachable the store falls back to
this process's memory (local dev, tests).

Each code allows OTP_MAX_ATTEMPTS guesses. A wrong guess counts against every live
code for that email on that gym; once the limit is reached the code is deleted and
the member has to request a new one. Without the limit a 6-digit code can be
brute-forced inside its 10-minute lifetime.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from datetime import datetime, timedelta
from threading import Lock
from typing import Dict, Optional, Tuple

from app.core.redis.cache import apply_prefix
from app.core.redis.client import get_redis_client
from app.core.settings import settings

log = logging.getLogger(__name__)

PURPOSES = ("login", "register", "password_reset")


def _max_attempts() -> int:
    return max(1, int(settings.OTP_MAX_ATTEMPTS))


def _codes_match(stored: str, given: str) -> bool:
    return hmac.compare_digest(str(stored).encode(), str(given).strip().encode())


def _key(email: str, purpose: str, tenant_id: Optional[str]) -> str:
    """Redis key. The email is hashed so addresses never appear in key names."""
    digest = hashlib.sha256(email.strip().lower().encode("utf-8")).hexdigest()[:32]
    return apply_prefix(f"otp:{tenant_id or '-'}:{digest}:{purpose}")


def _tries_key(key: str) -> str:
    return f"{key}:tries"


class OTPCache:
    """Redis-backed OTP store with an in-memory fallback and a wrong-guess limit."""

    def __init__(self) -> None:
        self._memory: Dict[str, dict] = {}
        self._lock = Lock()
        self._last_cleanup = time.time()

    # ------------------------------------------------------------------ write

    def store_otp(
        self,
        email: str,
        purpose: str,
        otp_code: str,
        expiry_minutes: int = 10,
        user_data: Optional[Dict] = None,
        tenant_id: Optional[str] = None,
    ) -> None:
        """Store a new code; it replaces any earlier code for this email + purpose."""
        key = _key(email, purpose, tenant_id)
        ttl = max(1, int(expiry_minutes * 60))
        now = datetime.utcnow()
        entry = {
            "otp_code": otp_code,
            "purpose": purpose,
            "expires_at": (now + timedelta(seconds=ttl)).isoformat(),
            "created_at": now.isoformat(),
        }
        if user_data:
            entry["user_data"] = user_data

        client = get_redis_client()
        if client is not None:
            try:
                pipe = client.pipeline()
                pipe.set(key, json.dumps(entry, default=str), ex=ttl)
                pipe.set(_tries_key(key), 0, ex=ttl)
                pipe.execute()
                return
            except Exception:
                log.warning("otp_store_redis_failed; using memory", exc_info=True)

        with self._lock:
            self._cleanup_memory()
            self._memory[key] = {**entry, "attempts": 0, "expires": time.time() + ttl}

    # ------------------------------------------------------------------- read

    def get_otp(self, email: str, purpose: str, tenant_id: Optional[str] = None) -> Optional[dict]:
        """The live entry (code, purpose, user_data) without consuming it, or None."""
        key = _key(email, purpose, tenant_id)
        client = get_redis_client()
        if client is not None:
            try:
                raw = client.get(key)
                if raw is not None:
                    return json.loads(raw)
            except Exception:
                log.warning("otp_get_redis_failed; using memory", exc_info=True)

        with self._lock:
            entry = self._memory.get(key)
            if entry is None or entry["expires"] < time.time():
                self._memory.pop(key, None)
                return None
            return {k: v for k, v in entry.items() if k not in ("attempts", "expires")}

    # ----------------------------------------------------------------- verify

    def verify_otp(
        self, email: str, otp_code: str, purpose: str, tenant_id: Optional[str] = None
    ) -> bool:
        """Check a code for one purpose; a correct code is consumed."""
        return self._check(_key(email, purpose, tenant_id), otp_code) is not None

    def verify_otp_any_purpose(
        self, email: str, otp_code: str, tenant_id: Optional[str] = None
    ) -> Tuple[bool, Optional[str], Optional[Dict]]:
        """
        Check a code against this email's live login / register / reset codes.
        Returns (is_valid, purpose, user_data); a correct code is consumed.
        """
        for purpose in PURPOSES:
            entry = self._check(_key(email, purpose, tenant_id), otp_code)
            if entry is not None:
                return True, purpose, entry.get("user_data")
        return False, None, None

    def _check(self, key: str, otp_code: str) -> Optional[dict]:
        """
        Count the guess first, then compare: at most OTP_MAX_ATTEMPTS comparisons are
        ever made against one code, even with concurrent requests.
        """
        client = get_redis_client()
        if client is not None:
            try:
                return self._check_redis(client, key, otp_code)
            except Exception:
                log.warning("otp_verify_redis_failed; using memory", exc_info=True)

        with self._lock:
            self._cleanup_memory()
            entry = self._memory.get(key)
            if entry is None:
                return None
            if entry["expires"] < time.time():
                del self._memory[key]
                return None
            entry["attempts"] += 1
            if entry["attempts"] > _max_attempts():
                del self._memory[key]
                return None
            if _codes_match(entry["otp_code"], otp_code):
                del self._memory[key]
                return entry
            if entry["attempts"] >= _max_attempts():
                del self._memory[key]
                log.info("otp_locked_after_max_attempts")
            return None

    @staticmethod
    def _check_redis(client, key: str, otp_code: str) -> Optional[dict]:
        raw = client.get(key)
        if raw is None:
            return None
        tries = client.incr(_tries_key(key))
        if tries == 1 and client.ttl(_tries_key(key)) < 0:
            # Counter created by this INCR (stored before this version): give it a TTL.
            client.expire(_tries_key(key), max(1, client.ttl(key)))
        if tries > _max_attempts():
            client.delete(key, _tries_key(key))
            return None
        entry = json.loads(raw)
        if _codes_match(entry.get("otp_code", ""), otp_code):
            # Only the request that actually deletes the key wins (no double use).
            if client.delete(key):
                client.delete(_tries_key(key))
                return entry
            return None
        if tries >= _max_attempts():
            client.delete(key, _tries_key(key))
            log.info("otp_locked_after_max_attempts")
        return None

    # ----------------------------------------------------------------- remove

    def remove_otp(self, email: str, purpose: str, tenant_id: Optional[str] = None) -> None:
        key = _key(email, purpose, tenant_id)
        client = get_redis_client()
        if client is not None:
            try:
                client.delete(key, _tries_key(key))
            except Exception:
                log.warning("otp_remove_redis_failed", exc_info=True)
        with self._lock:
            self._memory.pop(key, None)

    def clear_all(self) -> None:
        """Clear the in-memory fallback (tests)."""
        with self._lock:
            self._memory.clear()

    def _cleanup_memory(self) -> None:
        now = time.time()
        if now - self._last_cleanup < 300:
            return
        self._last_cleanup = now
        for key in [k for k, v in self._memory.items() if v["expires"] < now]:
            del self._memory[key]


# Global OTP store
otp_cache = OTPCache()
