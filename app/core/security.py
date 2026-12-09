import logging
import uuid
from datetime import datetime, timedelta
from typing import Optional
from jose import JWTError, jwt
import bcrypt
from passlib.hash import bcrypt_sha256 as _bcrypt_sha256
from app.core.settings import settings

logger = logging.getLogger(__name__)


def verify_password(plain_password: str, hashed_password: Optional[str]) -> bool:
    """
    Verify a password against a stored hash.

    Supports both formats found in tenant ``users.password_hash``:
    - raw bcrypt (``$2a$``/``$2b$``/``$2y$``), written by this service, and
    - passlib ``bcrypt_sha256`` (``$bcrypt-sha256$...``), written by the
      authentication service (staff created/invited there, password resets).
    """
    if not hashed_password or plain_password is None:
        return False

    try:
        if hashed_password.startswith("$bcrypt-sha256$"):
            return _bcrypt_sha256.verify(plain_password, hashed_password)

        # Ensure password is bytes
        password_bytes = plain_password.encode('utf-8')
        hash_bytes = hashed_password.encode('utf-8')

        # Verify password
        return bcrypt.checkpw(password_bytes, hash_bytes)
    except (ValueError, TypeError, Exception):
        # Handle bcrypt errors (e.g., password too long, invalid/unknown hash)
        return False


def get_password_hash(password: str) -> str:
    """
    Hash a password using bcrypt directly.
    """
    # Generate salt and hash password
    password_bytes = password.encode('utf-8')
    salt = bcrypt.gensalt()
    hashed = bcrypt.hashpw(password_bytes, salt)
    return hashed.decode('utf-8')


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    """
    Create a JWT access token.
    """
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.utcnow() + expires_delta
    else:
        expire = datetime.utcnow() + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)

    to_encode.setdefault("type", "access")
    # A per-token id (jti) and issued-at (iat) make the token individually
    # revocable (see revoke_token / _is_revoked) and auditable.
    to_encode.setdefault("jti", uuid.uuid4().hex)
    to_encode.setdefault("iat", datetime.utcnow())
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    return encoded_jwt


def verify_token(token: str) -> Optional[dict]:
    """
    Verify and decode a JWT token.
    """
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        return payload
    except JWTError:
        return None


# --- Token revocation (logout) -------------------------------------------------
# A denylist of revoked token ids (jti) kept in the shared Redis. Each entry
# expires with the token itself, so the list stays small and self-cleaning.
# The check fails OPEN: if Redis is unavailable, a valid-signature token is still
# accepted, so a Redis blip never logs the whole member base out.
_REVOKED_KEY_PREFIX = "revoked:jti:"


def _revocation_redis():
    """Best-effort handle to the Redis used for the revocation denylist, or None."""
    try:
        from app.core.redis.client import get_redis_client
        return get_redis_client()
    except Exception:  # pragma: no cover - defensive
        return None


def _is_revoked(jti: Optional[str]) -> bool:
    if not jti:
        return False
    client = _revocation_redis()
    if client is None:
        return False  # fail open
    try:
        return bool(client.exists(_REVOKED_KEY_PREFIX + jti))
    except Exception:
        logger.warning("Revocation check skipped: Redis unavailable", exc_info=True)
        return False  # fail open


def revoke_token(token: str) -> bool:
    """Revoke a token on logout by adding its id to the denylist.

    The entry is given a TTL equal to the token's own remaining lifetime, so it
    is dropped automatically once the token would have expired anyway. Returns
    True when the token is (or already was) unusable, False if it could not be
    recorded (e.g. Redis down) and may still be accepted until it expires.
    """
    payload = verify_token(token)
    if not payload:
        return False
    jti = payload.get("jti")
    if not jti:
        return False
    exp = payload.get("exp")
    ttl = int(exp - datetime.utcnow().timestamp()) if exp else 0
    if ttl <= 0:
        return True  # already expired; nothing to deny
    client = _revocation_redis()
    if client is None:
        return False
    try:
        client.setex(_REVOKED_KEY_PREFIX + jti, ttl, "1")
        return True
    except Exception:
        logger.warning("Failed to record token revocation in Redis", exc_info=True)
        return False


# Only these token types may act as a user session. Access tokens are stamped
# type="access"; refresh / verification / QR check-in tokens are signed with the
# same key but must never authenticate a user (token-type confusion).
_SESSION_TOKEN_TYPES = {"access"}


def verify_access_token(token: str) -> Optional[dict]:
    """Verify a user-session JWT, accepting only session token types.

    Tokens without a ``type`` are accepted as legacy access tokens, so this stays
    backward compatible with sessions issued before the claim existed; any other
    (non-session) type is rejected. A token that has been revoked (logout) is
    rejected regardless of type.
    """
    payload = verify_token(token)
    if payload is None:
        return None
    token_type = payload.get("type")
    if token_type is not None and token_type not in _SESSION_TOKEN_TYPES:
        return None
    if _is_revoked(payload.get("jti")):
        return None
    return payload


def create_verification_token(
    email: str,
    purpose: str,
    tenant_id: Optional[str] = None,
    expiry_minutes: int = 10,
) -> str:
    """
    Create a temporary verification token containing email, purpose, and optional tenant_id.
    tenant_id ties OTP to one gym when the same email exists on multiple tenants.
    """
    to_encode: dict = {
        "email": email,
        "purpose": purpose,
        "type": "verification",
    }
    if tenant_id:
        to_encode["tenant_id"] = tenant_id
    expire = datetime.utcnow() + timedelta(minutes=expiry_minutes)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    return encoded_jwt


def extract_verification_claims(token: str) -> Optional[dict]:
    """
    Decode verification JWT: email, purpose, tenant_id (if present).
    """
    payload = verify_token(token)
    if not payload or payload.get("type") != "verification":
        return None
    return {
        "email": payload.get("email"),
        "purpose": payload.get("purpose"),
        "tenant_id": payload.get("tenant_id"),
    }


def extract_email_from_token(token: str) -> Optional[str]:
    """
    Extract email from verification token.
    """
    claims = extract_verification_claims(token)
    return claims.get("email") if claims else None


def create_refresh_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    """
    Create a JWT refresh token with longer expiry.
    """
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.utcnow() + expires_delta
    else:
        expire = datetime.utcnow() + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    
    to_encode.setdefault("jti", uuid.uuid4().hex)
    to_encode.update({"exp": expire, "type": "refresh"})
    encoded_jwt = jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    return encoded_jwt


def verify_refresh_token(token: str) -> Optional[dict]:
    """
    Verify and decode a refresh token. A revoked (logged-out) token is rejected.
    """
    payload = verify_token(token)
    if payload and payload.get("type") == "refresh":
        if _is_revoked(payload.get("jti")):
            return None
        return payload
    return None


def create_class_checkin_token(
    *,
    booking_id: str,
    class_id: str,
    tenant_id: str,
    user_id: str,
    expires_delta: Optional[timedelta] = None,
) -> str:
    """
    Create a signed token used inside class attendance QR codes.
    """
    to_encode = {
        "type": "class_checkin",
        "booking_id": booking_id,
        "class_id": class_id,
        "tenant_id": tenant_id,
        "user_id": user_id,
    }
    expire = datetime.utcnow() + (
        expires_delta if expires_delta is not None else timedelta(hours=12)
    )
    to_encode["exp"] = expire
    return jwt.encode(to_encode, settings.QR_SIGNING_SECRET, algorithm=settings.ALGORITHM)


def verify_qr_token(token: str) -> Optional[dict]:
    """Verify a class check-in QR token.

    Tries the dedicated QR signing secret first, then falls back to SECRET_KEY so
    QR tokens issued before QR_SIGNING_SECRET was provisioned still validate during
    the transition. (When QR_SIGNING_SECRET is unset it equals SECRET_KEY, so this
    is a single check.)
    """
    for secret in (settings.QR_SIGNING_SECRET, settings.SECRET_KEY):
        if not secret:
            continue
        try:
            return jwt.decode(token, secret, algorithms=[settings.ALGORITHM])
        except JWTError:
            continue
    return None


def extract_class_checkin_claims(token: str) -> Optional[dict]:
    """
    Decode and validate a class attendance QR token.
    """
    payload = verify_qr_token(token)
    if not payload or payload.get("type") != "class_checkin":
        return None
    return {
        "booking_id": payload.get("booking_id"),
        "class_id": payload.get("class_id"),
        "tenant_id": payload.get("tenant_id"),
        "user_id": payload.get("user_id"),
    }
