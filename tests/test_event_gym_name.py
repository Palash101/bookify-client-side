"""Member-facing events carry the gym's name (the activities worker sends from it)."""
import asyncio

from app.core.events import publisher


class Recorder:
    def __init__(self):
        self.envelopes = []

    async def publish(self, envelope):
        self.envelopes.append(envelope)
        return "msg-1"


def publish(monkeypatch, event_type, data, name="101 Personal Training"):
    rec = Recorder()
    monkeypatch.setattr(publisher, "get_publisher", lambda: rec)
    monkeypatch.setattr(publisher, "gym_name", lambda tenant_id: name)
    asyncio.run(publisher.publish_event(event_type, "ORG-110", data))
    return rec.envelopes[0].data


def test_client_events_get_the_gym_name(monkeypatch):
    data = publish(monkeypatch, "client.login_otp", {"to": "a@b.com", "otp": "123456"})
    assert data["gym_name"] == "101 Personal Training" and data["otp"] == "123456"


def test_other_events_and_existing_names_are_left_alone(monkeypatch):
    assert "gym_name" not in publish(monkeypatch, "member.booking.created", {"x": 1})
    assert publish(monkeypatch, "client.message", {"gym_name": "Own name"})["gym_name"] == "Own name"


def test_unknown_gym_sends_without_a_name(monkeypatch):
    assert "gym_name" not in publish(monkeypatch, "client.booking.created", {"booking_id": "b"}, name=None)
