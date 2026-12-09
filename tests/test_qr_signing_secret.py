"""QR check-in tokens use a dedicated QR_SIGNING_SECRET, separate from the
user-session SECRET_KEY, with a transition fallback to SECRET_KEY.
"""
import uuid

from app.core import security
from app.core.security import (
    create_class_checkin_token,
    extract_class_checkin_claims,
    verify_qr_token,
    verify_token,
)


def _make_qr():
    return create_class_checkin_token(
        booking_id=str(uuid.uuid4()),
        class_id=str(uuid.uuid4()),
        tenant_id="t",
        user_id=str(uuid.uuid4()),
    )


def test_qr_token_validates_with_qr_secret_not_the_session_secret(monkeypatch):
    monkeypatch.setattr(security.settings, "QR_SIGNING_SECRET", "qr-secret-xyz")
    monkeypatch.setattr(security.settings, "SECRET_KEY", "session-secret-abc")
    tok = _make_qr()
    assert verify_qr_token(tok) is not None            # validates with the QR secret
    assert verify_token(tok) is None                   # but NOT the user-session secret
    assert extract_class_checkin_claims(tok) is not None


def test_qr_verify_falls_back_to_session_secret_in_transition(monkeypatch):
    # A token issued before a dedicated QR secret existed (signed with SECRET_KEY).
    monkeypatch.setattr(security.settings, "QR_SIGNING_SECRET", "legacy-secret")
    monkeypatch.setattr(security.settings, "SECRET_KEY", "legacy-secret")
    old_token = _make_qr()
    # A dedicated QR secret is now provisioned; the old token must still validate.
    monkeypatch.setattr(security.settings, "QR_SIGNING_SECRET", "new-qr-secret")
    monkeypatch.setattr(security.settings, "SECRET_KEY", "legacy-secret")
    assert verify_qr_token(old_token) is not None
