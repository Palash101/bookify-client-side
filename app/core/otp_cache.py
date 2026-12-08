"""OTP store for the member auth flow.

Storage strategy:

* **Redis (primary)** — shared across all app instances, native TTL. Used for
  every purpose (login / register / password_reset) whenever Redis is reachable.
* **``user_tokens`` master-DB table (fallback)** — used only when Redis is down,
  and only for ``login`` / ``password_reset``. **Register fails closed** when
  Redis is down, so a pending signup (which carries the bcrypt password hash) is
  never written to the database.

Brute-force protection (both backends): each issued code keeps a failed-attempt
counter; once it reaches ``settings.OTP_MAX_ATTEMPTS`` the code is discarded, so a
single code can be tried at most that many times against the 1,000,000 space.
Codes are compared in constant time. Pair this with endpoint/IP rate limiting on
OTP *issuance* (login / resend / forgot-password).
"""
from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

from app.core.settings import settings

logger = logging.getLogger(__name__)

# Purposes scanned by the "any purpose" verify, in priority order.
PURPOSES = ("login", "register", "password_reset")
# Purpose -> user_tokens.token_type for the DB fallback. Register is absent on
# purpose, which is how "register never touches the DB" is enforced.
_PURPOSE_TO_TOKEN_TYPE = {"login": "otp", "password_reset": "password_reset"}
_TOKEN_TYPE_TO_PURPOSE = {v: k for k, v in _PURPOSE_TO_TOKEN_TYPE.items()}
_DB_PURPOSES = tuple(_PURPOSE_TO_TOKEN_TYPE)  # ("login", "password_reset")


class OTPStoreUnavailable(Exception):
    """No backend could serve the request (Redis down and DB unusable / off-limits)."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _codes_match(stored: object, supplied: object) -> bool:
    """Constant-time compare so a wrong code leaks no timing signal."""
    return secrets.compare_digest(str(stored), str(supplied))


def _cap_reached(attempts: int) -> bool:
    return attempts >= settings.OTP_MAX_ATTEMPTS


# --------------------------------------------------------------------------- #
# Redis backend (primary)
# --------------------------------------------------------------------------- #
class RedisOTPStore:
    """OTP entries in Redis: ``otp:<tenant>:<email>:<purpose>`` -> JSON entry."""

    def __init__(self, cache=None):
        # Tests inject a fake cache; production uses the shared module instance.
        self._injected_cache = cache

    def _cache(self):
        if self._injected_cache is not None:
            return self._injected_cache
        from app.core.redis.cache import cache as redis_cache

        return redis_cache

    def _key(self, email: str, purpose: str, tenant_id: Optional[str]) -> str:
        return f"otp:{tenant_id or '_'}:{email}:{purpose}"

    def available(self) -> bool:
        try:
            from app.core.redis.client import breaker_is_open, get_redis_client

            return bool(settings.REDIS_ENABLED) and get_redis_client() is not None and not breaker_is_open()
        except Exception:  # pragma: no cover - never let a probe break auth
            logger.exception("Redis availability probe failed")
            return False

    def _remaining_ttl(self, entry: dict) -> int:
        expires = _as_aware(datetime.fromisoformat(entry["expires_at"]))
        return max(1, int((expires - _now()).total_seconds()))

    def store(self, email, purpose, otp_code, expiry_minutes, user_data, tenant_id, user_id=None) -> None:
        cache = self._cache()
        entry: Dict[str, Any] = {
            "otp_code": otp_code,
            "purpose": purpose,
            "expires_at": (_now() + timedelta(minutes=expiry_minutes)).isoformat(),
            "attempts": 0,
        }
        if user_data is not None:
            entry["user_data"] = user_data
        # store_otp semantics: a fresh code replaces any existing one for this key.
        cache.set(self._key(email, purpose, tenant_id), entry, ttl=int(expiry_minutes * 60))

    def _check_key(self, cache, key: str, otp_code: str):
        """(matched, user_data) for one key; counts/burns a wrong guess."""
        entry = cache.get(key)
        if not isinstance(entry, dict):
            return None
        if _as_aware(datetime.fromisoformat(entry["expires_at"])) <= _now():
            cache.delete(key)
            return None
        if _codes_match(entry.get("otp_code"), otp_code):
            cache.delete(key)
            return True, entry.get("user_data")
        entry["attempts"] = int(entry.get("attempts", 0)) + 1
        if _cap_reached(entry["attempts"]):
            cache.delete(key)
        else:
            cache.set(key, entry, ttl=self._remaining_ttl(entry))
        return False, None

    def verify_any(self, email, otp_code, tenant_id) -> Tuple[bool, Optional[str], Optional[Dict]]:
        cache = self._cache()
        for purpose in PURPOSES:
            result = self._check_key(cache, self._key(email, purpose, tenant_id), otp_code)
            if result is None:
                continue
            matched, user_data = result
            if matched:
                return True, purpose, user_data
            # Wrong guess against the live code for this purpose: stop here.
            return False, None, None
        return False, None, None

    def verify_one(self, email, otp_code, purpose, tenant_id) -> bool:
        cache = self._cache()
        result = self._check_key(cache, self._key(email, purpose, tenant_id), otp_code)
        return bool(result and result[0])

    def get(self, email, purpose, tenant_id) -> Optional[dict]:
        cache = self._cache()
        entry = cache.get(self._key(email, purpose, tenant_id))
        if not isinstance(entry, dict):
            return None
        if _as_aware(datetime.fromisoformat(entry["expires_at"])) <= _now():
            cache.delete(self._key(email, purpose, tenant_id))
            return None
        return entry

    def remove(self, email, purpose, tenant_id) -> None:
        cache = self._cache()
        cache.delete(self._key(email, purpose, tenant_id))

    def clear_all(self) -> None:
        try:
            self._cache().delete_prefix("otp:")
        except Exception:  # pragma: no cover
            logger.exception("Redis OTP clear_all failed")


# --------------------------------------------------------------------------- #
# user_tokens DB backend (fallback, login / password_reset only)
# --------------------------------------------------------------------------- #
class UserTokenOTPStore:
    """Fallback persistence in the shared master-DB ``user_tokens`` table."""

    def available(self) -> bool:
        # The fallback is attempted on demand; a failure surfaces as
        # OTPStoreUnavailable rather than being predicted here.
        return True

    def _session(self):
        from app.core.db.master_db import SessionLocal

        return SessionLocal()

    def store(self, email, purpose, otp_code, expiry_minutes, user_data, tenant_id, user_id=None) -> None:
        token_type = _PURPOSE_TO_TOKEN_TYPE.get(purpose)
        if token_type is None:
            # register (or anything else) must not be persisted to the DB.
            raise OTPStoreUnavailable(f"OTP purpose {purpose!r} cannot use the DB fallback")
        if not user_id:
            raise OTPStoreUnavailable("user_id is required for the DB OTP fallback")

        from sqlalchemy.exc import SQLAlchemyError

        from app.models.user_token import TokenTypeEnum, UserToken

        db = self._session()
        try:
            now = _now()
            # A fresh code invalidates any earlier unused one for this purpose.
            db.query(UserToken).filter(
                UserToken.organization_id == str(tenant_id),
                UserToken.email == email,
                UserToken.token_type == TokenTypeEnum(token_type),
                UserToken.is_used.is_(False),
            ).update({UserToken.is_used: True, UserToken.used_at: now}, synchronize_session=False)
            db.add(
                UserToken(
                    user_id=str(user_id),
                    organization_id=str(tenant_id),
                    email=email,
                    token_type=TokenTypeEnum(token_type),
                    token=secrets.token_urlsafe(48),
                    otp_code=otp_code,
                    meta={"attempts": 0, "purpose": purpose},
                    expires_at=now + timedelta(minutes=expiry_minutes),
                    is_used=False,
                )
            )
            db.commit()
        except SQLAlchemyError as exc:
            db.rollback()
            logger.exception("user_tokens OTP store failed")
            raise OTPStoreUnavailable("Could not persist OTP to the fallback store") from exc
        finally:
            db.close()

    def _rows(self, db, email, tenant_id, token_types):
        from app.models.user_token import TokenTypeEnum, UserToken

        return (
            db.query(UserToken)
            .filter(
                UserToken.organization_id == str(tenant_id),
                UserToken.email == email,
                UserToken.token_type.in_([TokenTypeEnum(t) for t in token_types]),
                UserToken.is_used.is_(False),
            )
            .order_by(UserToken.created_at.desc())
            .with_for_update()
            .all()
        )

    def _match_rows(self, db, rows, otp_code) -> Tuple[bool, Optional[str]]:
        now = _now()
        matched_purpose: Optional[str] = None
        for row in rows:
            if _as_aware(row.expires_at) <= now:
                row.is_used, row.used_at = True, now
                continue
            if _codes_match(row.otp_code, otp_code):
                row.is_used, row.used_at = True, now
                matched_purpose = _TOKEN_TYPE_TO_PURPOSE.get(row.token_type.value)
                break
            meta = dict(row.meta or {})
            meta["attempts"] = int(meta.get("attempts", 0)) + 1
            row.meta = meta  # reassign so SQLAlchemy tracks the JSONB change
            if _cap_reached(meta["attempts"]):
                row.is_used, row.used_at = True, now
        return (matched_purpose is not None), matched_purpose

    def verify_any(self, email, otp_code, tenant_id) -> Tuple[bool, Optional[str], Optional[Dict]]:
        from sqlalchemy.exc import SQLAlchemyError

        from app.models.user_token import TokenTypeEnum

        db = self._session()
        try:
            rows = self._rows(db, email, tenant_id, [t.value for t in (TokenTypeEnum.otp, TokenTypeEnum.password_reset)])
            matched, purpose = self._match_rows(db, rows, otp_code)
            db.commit()
            return matched, purpose, None  # DB fallback never carries register user_data
        except SQLAlchemyError as exc:
            db.rollback()
            logger.exception("user_tokens OTP verify failed")
            raise OTPStoreUnavailable("Could not verify OTP against the fallback store") from exc
        finally:
            db.close()

    def verify_one(self, email, otp_code, purpose, tenant_id) -> bool:
        token_type = _PURPOSE_TO_TOKEN_TYPE.get(purpose)
        if token_type is None:
            return False
        from sqlalchemy.exc import SQLAlchemyError

        db = self._session()
        try:
            rows = self._rows(db, email, tenant_id, [token_type])
            matched, _ = self._match_rows(db, rows, otp_code)
            db.commit()
            return matched
        except SQLAlchemyError as exc:
            db.rollback()
            logger.exception("user_tokens OTP verify_one failed")
            raise OTPStoreUnavailable("Could not verify OTP against the fallback store") from exc
        finally:
            db.close()

    def get(self, email, purpose, tenant_id) -> Optional[dict]:
        token_type = _PURPOSE_TO_TOKEN_TYPE.get(purpose)
        if token_type is None:
            return None
        from app.models.user_token import TokenTypeEnum, UserToken

        db = self._session()
        try:
            row = (
                db.query(UserToken)
                .filter(
                    UserToken.organization_id == str(tenant_id),
                    UserToken.email == email,
                    UserToken.token_type == TokenTypeEnum(token_type),
                    UserToken.is_used.is_(False),
                )
                .order_by(UserToken.created_at.desc())
                .first()
            )
            if row is None or _as_aware(row.expires_at) <= _now():
                return None
            return {"otp_code": row.otp_code, "purpose": purpose, "expires_at": row.expires_at, "attempts": int((row.meta or {}).get("attempts", 0))}
        finally:
            db.close()

    def remove(self, email, purpose, tenant_id) -> None:
        token_type = _PURPOSE_TO_TOKEN_TYPE.get(purpose)
        if token_type is None:
            return
        from app.models.user_token import TokenTypeEnum, UserToken

        db = self._session()
        try:
            db.query(UserToken).filter(
                UserToken.organization_id == str(tenant_id),
                UserToken.email == email,
                UserToken.token_type == TokenTypeEnum(token_type),
                UserToken.is_used.is_(False),
            ).update({UserToken.is_used: True, UserToken.used_at: _now()}, synchronize_session=False)
            db.commit()
        finally:
            db.close()


# --------------------------------------------------------------------------- #
# Facade: Redis first, user_tokens fallback (register is Redis-only)
# --------------------------------------------------------------------------- #
class OTPCache:
    """Public OTP API. Routes to Redis when up, else the DB fallback."""

    def __init__(self) -> None:
        self.redis_store = RedisOTPStore()
        self.db_store = UserTokenOTPStore()

    def _read_store(self):
        return self.redis_store if self.redis_store.available() else self.db_store

    def store_otp(
        self,
        email: str,
        purpose: str,
        otp_code: str,
        expiry_minutes: int = 10,
        user_data: Optional[Dict] = None,
        tenant_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> None:
        if self.redis_store.available():
            self.redis_store.store(email, purpose, otp_code, expiry_minutes, user_data, tenant_id, user_id)
            return
        # Redis down: only login / password_reset fall back to the DB. Register
        # fails closed so no pending signup (with its password hash) is persisted.
        if purpose not in _DB_PURPOSES:
            raise OTPStoreUnavailable("OTP service is temporarily unavailable; please try again shortly.")
        self.db_store.store(email, purpose, otp_code, expiry_minutes, user_data, tenant_id, user_id)

    def get_otp(self, email: str, purpose: str, tenant_id: Optional[str] = None) -> Optional[dict]:
        return self._read_store().get(email, purpose, tenant_id)

    def verify_otp(self, email: str, otp_code: str, purpose: str, tenant_id: Optional[str] = None) -> bool:
        return self._read_store().verify_one(email, otp_code, purpose, tenant_id)

    def verify_otp_any_purpose(
        self, email: str, otp_code: str, tenant_id: Optional[str] = None
    ) -> Tuple[bool, Optional[str], Optional[Dict]]:
        return self._read_store().verify_any(email, otp_code, tenant_id)

    def remove_otp(self, email: str, purpose: str, tenant_id: Optional[str] = None) -> None:
        self._read_store().remove(email, purpose, tenant_id)

    def clear_all(self) -> None:
        self.redis_store.clear_all()


# Global OTP store instance (name kept for existing imports).
otp_cache = OTPCache()
