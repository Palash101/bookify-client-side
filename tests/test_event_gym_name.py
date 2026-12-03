"""Member events carry the gym's name; code emails also carry its logo / contact /
social links. All read from Redis, the database only when Redis doesn't have them."""
import asyncio
from types import SimpleNamespace

from app.core import business_details as bd
from app.core.events import publisher


class Recorder:
    def __init__(self):
        self.envelopes = []

    async def publish(self, envelope):
        self.envelopes.append(envelope)
        return "msg-1"


def publish(monkeypatch, event_type, data, name="101 Personal Training", details=None):
    rec = Recorder()
    monkeypatch.setattr(publisher, "get_publisher", lambda: rec)
    monkeypatch.setattr(publisher, "gym_name", lambda tenant_id: name)
    monkeypatch.setattr(
        publisher, "business_details", lambda tenant_id: details or {"name": name, "logo_url": None}
    )
    asyncio.run(publisher.publish_event(event_type, "ORG-110", data))
    return rec.envelopes[0].data


def test_client_events_get_the_gym_name(monkeypatch):
    data = publish(monkeypatch, "client.booking.created", {"booking_id": "b"})
    assert data == {"booking_id": "b", "gym_name": "101 Personal Training"}


def test_code_emails_get_the_business_details(monkeypatch):
    details = {
        "name": "101 Personal Training",
        "logo_url": "https://cdn.example/logo.png",
        "support_email": "hello@101.qa",
        "support_phone": "+974 5555 0100",
        "social_links": {"instagram": "https://instagram.com/101pt"},
    }
    data = publish(monkeypatch, "client.login_otp", {"to": "a@b.com", "otp": "123456"}, details=details)
    assert data["gym_name"] == "101 Personal Training" and data["otp"] == "123456"
    assert data["business"] == {k: v for k, v in details.items() if k != "name"}


def test_other_events_and_existing_names_are_left_alone(monkeypatch):
    assert "gym_name" not in publish(monkeypatch, "member.booking.created", {"x": 1})
    assert publish(monkeypatch, "client.message", {"gym_name": "Own name"})["gym_name"] == "Own name"


def test_unknown_gym_sends_without_a_name(monkeypatch):
    assert "gym_name" not in publish(monkeypatch, "client.booking.created", {"booking_id": "b"}, name=None)


def test_name_comes_from_redis_without_touching_the_database(monkeypatch):
    monkeypatch.setattr(bd.cache, "get", lambda key, model=None: {"name": " 101 PT "} if key == "t:ORG-110" else None)
    monkeypatch.setattr(bd, "_name_from_master", lambda tenant_id: (_ for _ in ()).throw(AssertionError("DB hit")))
    assert bd.gym_name("ORG-110") == "101 PT"


def test_business_details_from_the_cached_website_settings(monkeypatch):
    monkeypatch.setattr(bd, "gym_name", lambda tenant_id: "101 PT")
    monkeypatch.setattr(bd.settings, "MEDIA_PUBLIC_BASE_URL", "https://storage.googleapis.com/bucket/")
    config = SimpleNamespace(
        logo_url="tenants/ORG-110/website/logo.png",
        footer_logo=None,
        support_email=" hello@101.qa ",
        support_phone="",
        social_links={"instagram": "https://instagram.com/101pt", "x": "not a link", "facebook": ""},
    )
    monkeypatch.setattr(bd, "_website", lambda tenant_id: config)
    assert bd.business_details("ORG-110") == {
        "name": "101 PT",
        "logo_url": "https://storage.googleapis.com/bucket/tenants/ORG-110/website/logo.png",
        "support_email": "hello@101.qa",
        "support_phone": None,
        "social_links": {"instagram": "https://instagram.com/101pt"},
    }
    monkeypatch.setattr(bd, "_website", lambda tenant_id: None)  # no website settings: all empty
    assert bd.business_details("ORG-110")["logo_url"] is None
