"""Token-type confusion: non-session tokens must not authenticate as a user.

Refresh, verification, and QR check-in tokens are signed with the same key as
access tokens, so the user-auth path must reject them by their ``type`` claim.
Access tokens carry no ``type``, so they are still accepted (backward compatible).
"""
import uuid

from app.core.security import (
    create_access_token,
    create_class_checkin_token,
    create_refresh_token,
    create_verification_token,
    verify_access_token,
)


def test_access_token_is_accepted():
    tok = create_access_token({"sub": str(uuid.uuid4()), "tenant_id": "t"})
    assert verify_access_token(tok) is not None


def test_refresh_token_is_rejected():
    tok = create_refresh_token({"sub": str(uuid.uuid4()), "tenant_id": "t"})
    assert verify_access_token(tok) is None


def test_verification_token_is_rejected():
    tok = create_verification_token(email="a@b.com", purpose="login")
    assert verify_access_token(tok) is None


def test_qr_checkin_token_is_rejected():
    tok = create_class_checkin_token(
        booking_id=str(uuid.uuid4()),
        class_id=str(uuid.uuid4()),
        tenant_id="t",
        user_id=str(uuid.uuid4()),
    )
    assert verify_access_token(tok) is None
