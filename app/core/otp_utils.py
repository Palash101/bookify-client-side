import secrets
from datetime import datetime, timedelta
from typing import Tuple, Optional, Dict
from app.core.otp_cache import otp_cache


def generate_otp() -> str:
    """
    Generate a cryptographically secure, uniform 6-digit OTP (100000-999999).

    Uses ``secrets`` rather than ``random``: the latter's Mersenne Twister is
    predictable from observed outputs, which must never gate authentication.
    """
    return str(100000 + secrets.randbelow(900000))


def create_otp(
    email: str,
    purpose: str,
    expiry_minutes: int = 10,
    user_data: Optional[Dict] = None,
    tenant_id: Optional[str] = None,
    user_id: Optional[str] = None,
) -> str:
    """
    Create and store an OTP (Redis primary, user_tokens DB fallback).

    Args:
        email: User email
        purpose: Purpose of OTP ('login', 'register' or 'password_reset')
        expiry_minutes: OTP expiry time in minutes (default: 10)
        user_data: Optional user data to store (registration only; Redis-only)
        tenant_id: Gym the OTP is scoped to
        user_id: Tenant user id, required by the DB fallback for login /
            password_reset (register never uses the DB, so it may be None)

    Returns:
        str: Generated OTP code

    Raises:
        OTPStoreUnavailable: Redis is down and the request can't use the DB
            fallback (e.g. a register OTP, which fails closed).
    """
    otp_code = generate_otp()

    # Replaces any existing OTP for the same email+purpose.
    otp_cache.store_otp(
        email,
        purpose,
        otp_code,
        expiry_minutes,
        user_data,
        tenant_id=tenant_id,
        user_id=user_id,
    )

    return otp_code


def get_otp(
    email: str, purpose: str, tenant_id: Optional[str] = None
) -> Optional[Dict]:
    """
    Get a non-expired OTP entry from cache (does not consume it).
    """
    return otp_cache.get_otp(email, purpose, tenant_id=tenant_id)


def verify_otp(
    email: str, otp_code: str, purpose: str, tenant_id: Optional[str] = None
) -> bool:
    """
    Verify an OTP from session cache.
    
    Args:
        email: User email
        otp_code: OTP code to verify
        purpose: Purpose of OTP ('login' or 'register')
    
    Returns:
        bool: True if OTP is valid, False otherwise
    """
    return otp_cache.verify_otp(email, otp_code, purpose, tenant_id=tenant_id)


def verify_otp_any_purpose(
    email: str, otp_code: str, tenant_id: Optional[str] = None
) -> Tuple[bool, Optional[str], Optional[Dict]]:
    """
    Verify an OTP for any purpose (login or register) from session cache.
    
    Args:
        email: User email
        otp_code: OTP code to verify
    
    Returns:
        tuple: (is_valid, purpose, user_data) where purpose is 'login' or 'register' or None,
               and user_data is stored user data (for registration) or None
    """
    return otp_cache.verify_otp_any_purpose(email, otp_code, tenant_id=tenant_id)
