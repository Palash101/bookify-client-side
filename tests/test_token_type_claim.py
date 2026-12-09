"""Phase 2b: access tokens are stamped type="access" and the user-session
verifier is an allow-list.

- New access tokens carry ``type: "access"``.
- Legacy tokens with no ``type`` are still accepted (backward compatible with
  sessions issued before the claim existed).
- Any other (non-session) ``type`` (refresh / verification / QR) is rejected,
  even if the token is otherwise valid and signed with the right key.
"""
from datetime import datetime, timedelta

from jose import jwt

from app.core import security
from app.core.security import (
    create_access_token,
    verify_access_token,
    verify_token,
)


def test_access_token_is_stamped_type_access():
    tok = create_access_token({"sub": "123"})
    payload = verify_token(tok)
    assert payload is not None
    assert payload.get("type") == "access"


def test_access_token_accepted_as_user_session():
    tok = create_access_token({"sub": "123"})
    assert verify_access_token(tok) is not None


def test_legacy_token_without_type_is_accepted():
    claims = {"sub": "123", "exp": datetime.utcnow() + timedelta(minutes=5)}
    tok = jwt.encode(claims, security.settings.SECRET_KEY, algorithm=security.settings.ALGORITHM)
    assert verify_access_token(tok) is not None


def test_unknown_token_type_is_rejected():
    claims = {
        "sub": "123",
        "type": "verification",
        "exp": datetime.utcnow() + timedelta(minutes=5),
    }
    tok = jwt.encode(claims, security.settings.SECRET_KEY, algorithm=security.settings.ALGORITHM)
    assert verify_access_token(tok) is None
