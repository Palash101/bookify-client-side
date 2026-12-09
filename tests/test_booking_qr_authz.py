"""The check-in QR is a scannable credential, so it is only handed to the booking
owner (authenticated) or to someone holding a valid QR/check-in token.

Regression guard: previously, omitting ``?token=`` skipped every authorization
check, so anyone who could resolve the tenant could read another member's QR
(attendance fraud). These tests pin the fix.
"""
from __future__ import annotations

from tests.conftest import TENANT_ID
from tests.test_booking_rules import _book, bf, gym  # noqa: F401  (fixtures)
from tests.test_booking_qr_email import qr_booking, sent  # noqa: F401  (fixtures)


def _qr(class_id, booking_id):
    return f"/api/v1/client/classes/{class_id}/bookings/{booking_id}/qr"


def test_qr_json_without_auth_or_token_is_refused(qr_booking, client):
    # No bearer, no token (the client fixture still resolves the tenant via its
    # default X-Tenant-Key header): must not leak the QR.
    path = _qr(qr_booking["class_id"], qr_booking["booking_id"])
    assert client.get(path).status_code in (401, 403)


def test_qr_view_without_auth_or_token_is_refused(qr_booking, client):
    # The public /qr/view browser page resolves the tenant from ?tenant_id, but
    # with no capability token and no session it must still refuse.
    path = (f"/api/v1/client/classes/{qr_booking['class_id']}"
            f"/bookings/{qr_booking['booking_id']}/qr/view?tenant_id={TENANT_ID}")
    assert client.get(path).status_code in (401, 403)


def test_owner_can_view_qr_with_bearer(qr_booking, client):
    # The booking owner, authenticated, may see their own QR without a token.
    path = _qr(qr_booking["class_id"], qr_booking["booking_id"])
    r = client.get(path, headers=qr_booking["member"]["auth"])
    assert r.status_code == 200, r.text
    assert r.json()["data"]["qr_token"]


def test_other_member_cannot_view_someone_elses_qr(qr_booking, client, bf):
    # A different authenticated member on the same tenant is not the owner.
    other = bf.member()
    path = _qr(qr_booking["class_id"], qr_booking["booking_id"])
    assert client.get(path, headers=other["auth"]).status_code in (401, 403)
