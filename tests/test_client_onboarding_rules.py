"""Gym onboarding rules in the member API (the database flow is covered end to end)."""
from types import SimpleNamespace

import pytest

from app.schemas.gym_config_value import GymConfigValue
from app.services import onboarding_service as ob


def test_off_by_default_and_parsed_when_present():
    assert GymConfigValue.model_validate({}).client_onboarding.joining_fee.enabled is False
    cfg = GymConfigValue.model_validate(
        {"client_onboarding": {"joining_fee": {"enabled": True, "amount": 1000, "label": "Joining"},
                               "waiver": {"enabled": True, "required_before": "purchase"}}}
    )
    assert cfg.client_onboarding.joining_fee.amount == 1000
    assert cfg.client_onboarding.waiver.required_before == "purchase"


@pytest.mark.parametrize(
    "required_before, action, blocked",
    [("booking", "booking", True), ("booking", "purchase", False),
     ("purchase", "purchase", True), ("purchase", "booking", False),
     ("both", "booking", True), ("both", "purchase", True)],
)
def test_waiver_blocks_only_the_chosen_action(monkeypatch, required_before, action, blocked):
    monkeypatch.setattr(ob, "waiver_status", lambda *a: {"required": True, "required_before": required_before})
    message = ob.ensure_waiver_signed(None, "ORG-1", SimpleNamespace(id="u"), None, action)
    assert bool(message) is blocked


def test_nothing_blocks_once_signed(monkeypatch):
    monkeypatch.setattr(ob, "waiver_status", lambda *a: {"required": False, "required_before": "both"})
    assert ob.ensure_waiver_signed(None, "ORG-1", SimpleNamespace(id="u"), None, "booking") is None
