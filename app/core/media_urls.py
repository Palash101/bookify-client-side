"""Media URLs in website content, without expiring signature tokens."""
from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

_GCS_HOSTS = {"storage.googleapis.com", "storage.cloud.google.com"}


def _is_gcs_url(value: str) -> bool:
    if not value.startswith(("http://", "https://")):
        return False
    host = (urlparse(value).netloc or "").split(":")[0].lower()
    return host in _GCS_HOSTS or host.endswith(".storage.googleapis.com")


def strip_media_tokens(data: Any) -> Any:
    """Copy of a JSON value with the signature query removed from every GCS URL.

    The dashboard used to save theme images/videos as signed URLs, which stop
    working an hour later. The media bucket is publicly readable, so the plain
    object URL always works. Other URLs (e.g. a YouTube ``?v=``) are left alone.
    """
    if isinstance(data, dict):
        return {k: strip_media_tokens(v) for k, v in data.items()}
    if isinstance(data, list):
        return [strip_media_tokens(v) for v in data]
    if isinstance(data, str) and "?" in data and _is_gcs_url(data.strip()):
        return data.strip().split("?", 1)[0]
    return data
