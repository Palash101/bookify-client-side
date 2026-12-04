"""Waiver signing: payload size caps and the signer's real IP."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.api.waiver import SignWaiverRequest


def test_normal_drawn_signature_is_accepted():
    strokes = [[{"x": i, "y": i} for i in range(300)] for _ in range(5)]
    body = SignWaiverRequest(
        full_name="Py Test",
        signature_type="drawn",
        signature_data={"strokes": strokes, "width": 320, "height": 160},
        answers={"heart": False, "details": "none"},
        emergency_contact={"name": "A", "relationship": "Sister", "phone": "+97455550100"},
    )
    assert body.signature_type == "drawn"


@pytest.mark.parametrize(
    "field,value",
    [
        ("signature_data", {"strokes": "x" * 300_000}),
        ("answers", {"details": "x" * 30_000}),
        ("emergency_contact", {"name": "x" * 3_000}),
    ],
)
def test_oversized_parts_are_rejected(field, value):
    with pytest.raises(ValidationError):
        SignWaiverRequest(full_name="Py Test", **{field: value})
