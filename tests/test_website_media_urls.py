"""Website sections are served with plain (non-expiring) media URLs."""
from app.core.media_urls import strip_media_tokens

PLAIN = "https://storage.googleapis.com/bucket/tenants/ORG-1/section/hero.jpg"
SIGNED = PLAIN + "?X-Goog-Algorithm=GOOG4-RSA-SHA256&X-Goog-Expires=3600&X-Goog-Signature=abc"


def test_strips_gcs_tokens_only():
    data = {"sections": [
        {"imageUrl": SIGNED, "videoUrl": "https://youtu.be/x?t=3", "text": "Why? Because"},
        {"contentList": [{"imageUrl": SIGNED}, {"imageUrl": PLAIN}]},
    ]}
    out = strip_media_tokens(data)
    assert out["sections"][0] == {"imageUrl": PLAIN, "videoUrl": "https://youtu.be/x?t=3", "text": "Why? Because"}
    assert out["sections"][1]["contentList"] == [{"imageUrl": PLAIN}, {"imageUrl": PLAIN}]
    assert data["sections"][0]["imageUrl"] == SIGNED
    assert strip_media_tokens(None) is None
