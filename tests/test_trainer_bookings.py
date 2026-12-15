"""Trainer portal — on-behalf booking paths (app/api/trainer.py).

A trainer books/cancels a client into slots the trainer teaches, with package
payment. Covers: the happy path, the on_behalf bypasses (private program and the
can_book_online / assignment refusal that block the member's own app booking),
cancel + refund, the ownership guards (can't touch another trainer's slot), the
role gate, and assign-client-to-self. Plus the create-slot-then-book flow.

Runs in the dev-env client container, like the other booking tests:
    docker compose -f docker-compose.yml -f docker-compose.localdb.yml \
        exec -T client python -m pytest tests/test_trainer_bookings.py -q
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta

import pytest

from tests.conftest import TENANT_ID
from tests.test_booking_rules import TZ, BookingFactory, _book, bf, gym  # noqa: F401

API = "/api/v1/client"
TAPI = f"{API}/trainer"


# --------------------------------------------------------------------------- helpers
def _trainer(bf):
    """A user the get_current_trainer gate accepts (user_type=trainer)."""
    u = bf.base.user()
    bf._exec("update users set user_type = 'trainer', first_name = 'Coach' where id = :id", id=u["id"])
    return u


def _slot_by(bf, trainer, program_id, **kw):
    """A package class taught by `trainer` (so assert_my_class passes)."""
    bf._trainer = trainer
    cid = bf.gym_class(program_id=program_id, booking_type="packages", **kw)
    bf._trainer = None
    return cid


def _make_private(bf, program_id):
    bf._exec("update training_programs set is_private = true where id = :id", id=program_id)


def _tbook(client, trainer, *, client_id, class_id, up_id, seat_id=None, notes=None):
    body = {
        "client_id": str(client_id),
        "class_id": str(class_id),
        "user_package_purchase_id": str(up_id),
    }
    if seat_id is not None:
        body["seat_id"] = seat_id
    if notes is not None:
        body["notes"] = notes
    return client.post(f"{TAPI}/bookings", json=body, headers=trainer["auth"])


def _tcancel(client, trainer, booking_id, reason="pytest"):
    return client.post(f"{TAPI}/bookings/{booking_id}/cancel", json={"reason": reason}, headers=trainer["auth"])


@pytest.fixture()
def setup(bf):
    loc = bf.location()
    prog = bf.program(loc)
    trainer = _trainer(bf)
    member = bf.member()
    return {"bf": bf, "loc": loc, "prog": prog, "trainer": trainer, "member": member}


# ------------------------------------------------------------------ happy path
def test_trainer_books_client_into_their_slot_with_package(client, gym, setup):
    s = setup
    class_id = _slot_by(s["bf"], s["trainer"], s["prog"])
    up = s["bf"].package(s["member"]["id"])
    before = s["bf"].sessions_left(up)

    r = _tbook(client, s["trainer"], client_id=s["member"]["id"], class_id=class_id, up_id=up,
               notes="VIP")
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["status"] == "confirmed"
    assert data["client_id"] == str(s["member"]["id"])
    assert data["payment_mode"] == "package"
    assert s["bf"].sessions_left(up) == before - 1

    booking = s["bf"].booking(uuid.UUID(data["booking_id"]))
    assert booking["user_id"] == s["member"]["id"]  # booking owned by the client, not the trainer
    assert "Booked by trainer" in (booking["notes"] or "")
    assert "VIP" in (booking["notes"] or "")


# --------------------------------------------------- on_behalf bypasses the app gates
def test_on_behalf_bypasses_private_program(client, gym, setup):
    """A private program blocks the member's own booking, but a trainer may book it."""
    s = setup
    _make_private(s["bf"], s["prog"])
    class_id = _slot_by(s["bf"], s["trainer"], s["prog"])

    # Member booking themselves is pushed to the front desk.
    up_self = s["bf"].package(s["member"]["id"])
    r_self = _book(client, class_id, s["member"], "package", up_self)
    assert r_self.status_code == 400
    assert "front desk" in r_self.text

    # Trainer booking on behalf goes through.
    up = s["bf"].package(s["member"]["id"])
    r = _tbook(client, s["trainer"], client_id=s["member"]["id"], class_id=class_id, up_id=up)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "confirmed"


def test_on_behalf_bypasses_can_book_online(client, gym, setup):
    """can_book_online=false stops the member, not the trainer booking for them."""
    s = setup
    s["bf"]._exec("update users set can_book_online = false where id = :id", id=s["member"]["id"])
    class_id = _slot_by(s["bf"], s["trainer"], s["prog"])

    up_self = s["bf"].package(s["member"]["id"])
    r_self = _book(client, class_id, s["member"], "package", up_self)
    assert r_self.status_code == 400
    assert "contact the gym" in r_self.text.lower()

    up = s["bf"].package(s["member"]["id"])
    r = _tbook(client, s["trainer"], client_id=s["member"]["id"], class_id=class_id, up_id=up)
    assert r.status_code == 200, r.text


# ------------------------------------------------------------------- cancel + refund
def test_trainer_cancel_refunds_package_session(client, gym, setup):
    s = setup
    class_id = _slot_by(s["bf"], s["trainer"], s["prog"])
    up = s["bf"].package(s["member"]["id"])
    r = _tbook(client, s["trainer"], client_id=s["member"]["id"], class_id=class_id, up_id=up)
    assert r.status_code == 200, r.text
    booking_id = r.json()["data"]["booking_id"]
    assert s["bf"].sessions_left(up) == 9

    r = _tcancel(client, s["trainer"], booking_id)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "cancelled"
    assert s["bf"].sessions_left(up) == 10  # within the free window -> refunded

    booking = s["bf"].booking(uuid.UUID(booking_id))
    assert booking["cancelled_by_user_id"] == s["trainer"]["id"]


# --------------------------------------------------------------- ownership guards
def test_cannot_book_into_another_trainers_slot(client, gym, setup):
    s = setup
    other = _trainer(s["bf"])
    class_id = _slot_by(s["bf"], other, s["prog"])  # taught by someone else
    up = s["bf"].package(s["member"]["id"])

    r = _tbook(client, s["trainer"], client_id=s["member"]["id"], class_id=class_id, up_id=up)
    assert r.status_code == 404, r.text
    assert s["bf"].sessions_left(up) == 10  # nothing deducted


def test_cannot_cancel_booking_in_another_trainers_slot(client, gym, setup):
    s = setup
    other = _trainer(s["bf"])
    class_id = _slot_by(s["bf"], other, s["prog"])
    up = s["bf"].package(s["member"]["id"])
    # The other trainer books their own client in.
    r = _tbook(client, other, client_id=s["member"]["id"], class_id=class_id, up_id=up)
    assert r.status_code == 200, r.text
    booking_id = r.json()["data"]["booking_id"]

    # Our trainer may not cancel it.
    r = _tcancel(client, s["trainer"], booking_id)
    assert r.status_code == 404, r.text
    assert s["bf"].booking(uuid.UUID(booking_id))["status"] == "confirmed"


# ------------------------------------------------------------------- role gate
def test_member_cannot_use_trainer_booking(client, gym, setup):
    s = setup
    class_id = _slot_by(s["bf"], s["trainer"], s["prog"])
    up = s["bf"].package(s["member"]["id"])
    # A plain member hitting the trainer endpoint.
    r = _tbook(client, s["member"], client_id=s["member"]["id"], class_id=class_id, up_id=up)
    assert r.status_code == 403, r.text


# ------------------------------------------------------------- assign client to self
def test_assign_client_to_self_is_idempotent_and_lists_in_mine(client, gym, setup):
    s = setup
    path = f"{TAPI}/clients/{s['member']['id']}/assign"

    r1 = client.post(path, headers=s["trainer"]["auth"])
    assert r1.status_code == 200, r1.text
    assert r1.json()["created"] is True

    r2 = client.post(path, headers=s["trainer"]["auth"])
    assert r2.status_code == 200, r2.text
    assert r2.json()["created"] is False  # already assigned

    r = client.get(f"{TAPI}/clients?scope=mine", headers=s["trainer"]["auth"])
    assert r.status_code == 200, r.text
    assert str(s["member"]["id"]) in {c["id"] for c in r.json()["data"]}


# ----------------------------------------------------------- create slot then book
def test_create_slot_then_book_client(client, gym, setup):
    s = setup
    day = (datetime.now(TZ) + timedelta(days=2)).date().isoformat()
    r = client.post(
        f"{TAPI}/slots",
        json={
            "program_id": s["prog"],
            "class_date": day,
            "start_time": "09:00:00",
            "end_time": "10:00:00",
            "max_bookings": 1,
        },
        headers=s["trainer"]["auth"],
    )
    assert r.status_code == 200, r.text
    slot = r.json()["data"]
    class_id = slot["id"]
    assert slot["capacity"] == 1 and slot["booked"] == 0
    s["bf"].classes.append(uuid.UUID(class_id))  # so teardown removes it + its bookings

    up = s["bf"].package(s["member"]["id"])
    r = _tbook(client, s["trainer"], client_id=s["member"]["id"], class_id=class_id, up_id=up)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "confirmed"
    assert s["bf"].sessions_left(up) == 9
