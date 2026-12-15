"""Member self-cancel: credit/refund follows the gym's cancellation window.

A booking cancelled inside the free window (now <= start - cancellation_window_hours)
is refunded in full and marked `cancelled`; cancelled outside the window it becomes
`late_cancelled` with no refund. When the gym disallows late cancellations, a cancel
past the window is rejected outright.

Classes here start 2 days (~48h) ahead, so cancellation_window_hours=24 is inside the
window and 72 is outside — no wall-clock flakiness.

Runs in the dev-env client container, like the other booking tests:
    docker compose -f docker-compose.yml -f docker-compose.localdb.yml \
        exec -T client python -m pytest tests/test_booking_cancel_window.py -q
"""
from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from tests.test_booking_rules import BookingFactory, _book, _cancel, bf, gym  # noqa: F401

WITHIN_HOURS = 24   # cutoff 24h before a 48h-ahead class -> we're inside the window
OUTSIDE_HOURS = 72  # cutoff is in the past -> we're outside the window


@pytest.fixture()
def place(bf):
    loc = bf.location()
    return {"bf": bf, "loc": loc, "prog": bf.program(loc)}


# ------------------------------------------------------------------- package (session)
@pytest.mark.parametrize(
    "window_hours, expected_status, refunded",
    [(WITHIN_HOURS, "cancelled", True), (OUTSIDE_HOURS, "late_cancelled", False)],
    ids=["inside-window-refunds", "outside-window-keeps-session"],
)
def test_package_session_refund_follows_window(client, bf, gym, place, window_hours, expected_status, refunded):
    gym(
        booking_settings__allow_late_cancellations=True,
        booking_settings__cancellation_window_hours=window_hours,
    )
    member = bf.member()
    class_id = bf.gym_class(program_id=place["prog"])  # packages, 48h ahead
    up = bf.package(member["id"])

    r = _book(client, class_id, member, "package", up)
    assert r.status_code == 200, r.text
    booking_id = r.json()["data"]["booking_id"]
    assert bf.sessions_left(up) == 9  # one deducted on booking

    r = _cancel(client, class_id, booking_id, member)
    assert r.status_code == 200, r.text
    assert bf.booking(uuid.UUID(booking_id))["status"] == expected_status
    assert bf.sessions_left(up) == (10 if refunded else 9)


# ---------------------------------------------------------------------- wallet (credit)
@pytest.mark.parametrize(
    "window_hours, expected_status, refunded",
    [(WITHIN_HOURS, "cancelled", True), (OUTSIDE_HOURS, "late_cancelled", False)],
    ids=["inside-window-credits", "outside-window-keeps-money"],
)
def test_wallet_credit_follows_window(client, bf, gym, place, window_hours, expected_status, refunded):
    gym(
        booking_settings__allow_late_cancellations=True,
        booking_settings__cancellation_window_hours=window_hours,
    )
    member = bf.member(wallet=Decimal("100"))
    class_id = bf.gym_class(program_id=place["prog"], booking_type="price", price=Decimal("15"))

    r = _book(client, class_id, member, "wallet")
    assert r.status_code == 200, r.text
    booking_id = r.json()["data"]["booking_id"]
    assert bf.wallet(member["id"]) == Decimal("85")

    r = _cancel(client, class_id, booking_id, member)
    assert r.status_code == 200, r.text
    assert bf.booking(uuid.UUID(booking_id))["status"] == expected_status

    directions = [t["direction"] for t in bf.wallet_txns(member["id"])]
    if refunded:
        assert bf.wallet(member["id"]) == Decimal("100")
        assert directions == ["debit", "credit"]
    else:
        assert bf.wallet(member["id"]) == Decimal("85")
        assert directions == ["debit"]


# ------------------------------------------------ late cancellations disallowed = blocked
def test_cancel_past_window_rejected_when_late_not_allowed(client, bf, gym, place):
    gym(
        booking_settings__allow_late_cancellations=False,
        booking_settings__cancellation_window_hours=OUTSIDE_HOURS,
    )
    member = bf.member()
    class_id = bf.gym_class(program_id=place["prog"])
    up = bf.package(member["id"])
    r = _book(client, class_id, member, "package", up)
    assert r.status_code == 200, r.text
    booking_id = r.json()["data"]["booking_id"]

    r = _cancel(client, class_id, booking_id, member)
    assert r.status_code == 400, r.text
    assert "72" in r.json()["detail"]  # "Cancellation allowed only 72h before class start"
    # Nothing changed: still confirmed, session not refunded.
    assert bf.booking(uuid.UUID(booking_id))["status"] == "confirmed"
    assert bf.sessions_left(up) == 9
