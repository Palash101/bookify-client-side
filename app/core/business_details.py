"""The gym's details for member emails: name, logo, support contact and social links.

Read from Redis, which the rest of the platform already keeps warm:

* name    -> ``t:{tenant}``             the organization payload (auth service / tenant
                                        middleware); master DB only when it is missing.
* website -> ``t:{tenant}:web_config``  the website settings cache (logo, support email /
                                        phone, social links), cleared by the main backend
                                        whenever the gym edits them; tenant DB on a miss.

Database fallbacks are remembered in-process for a few minutes, so a gym whose Redis
keys are cold costs one query per process every few minutes, not one per email.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Optional

from app.core.logging import get_logger
from app.core.redis.cache import cache, tenant_key
from app.core.settings import settings

log = get_logger(__name__)

_TTL_SECONDS = 300
_names: dict[str, tuple[float, Optional[str]]] = {}
_lock = threading.Lock()


def media_url(path: Optional[str]) -> Optional[str]:
    """A stored media path as a public URL (absolute URLs are kept as they are)."""
    value = (path or "").strip()
    if not value:
        return None
    if value.lower().startswith(("http://", "https://")):
        return value
    base = (settings.MEDIA_PUBLIC_BASE_URL or "").strip().rstrip("/")
    return f"{base}/{value.lstrip('/')}" if base else None


def _name_from_master(tenant_id: str) -> Optional[str]:
    now = time.monotonic()
    with _lock:
        hit = _names.get(tenant_id)
    if hit and now - hit[0] < _TTL_SECONDS:
        return hit[1]
    try:
        from app.core.db.master_db import SessionLocal
        from app.models.master_org import Organization

        with SessionLocal() as db:
            row = db.query(Organization.name).filter(Organization.organization_id == tenant_id).first()
        name = ((row[0] or "").strip() or None) if row else None
    except Exception:  # a lookup failure must never stop the event
        log.warning("gym_name_lookup_failed tenant_id=%s", tenant_id, exc_info=True)
        return hit[1] if hit else None
    with _lock:
        _names[tenant_id] = (now, name)
    return name


def gym_name(tenant_id: str) -> Optional[str]:
    """The gym's name, or None when unknown (the email then uses the default sender)."""
    tenant_id = (tenant_id or "").strip()
    if not tenant_id:
        return None
    payload = cache.get(tenant_key(tenant_id))
    if isinstance(payload, dict) and str(payload.get("name") or "").strip():
        return str(payload["name"]).strip()
    return _name_from_master(tenant_id)


def _website(tenant_id: str):
    """The cached website settings; opening the session costs nothing on a cache hit."""
    try:
        from app.core.db.session import get_session_factory
        from app.services.tenant_website_config_service import TenantWebsiteConfigService

        with get_session_factory(tenant_id)() as db:
            return TenantWebsiteConfigService.get_active_config(db, tenant_id)
    except Exception:
        log.warning("website_config_lookup_failed tenant_id=%s", tenant_id, exc_info=True)
        return None


def _social_links(raw: Any) -> dict[str, str]:
    """{network: url} for the links that are real web addresses."""
    if not isinstance(raw, dict):
        return {}
    links = {}
    for network, url in raw.items():
        value = str(url or "").strip()
        if value.lower().startswith(("http://", "https://")):
            links[str(network)] = value
    return links


def business_details(tenant_id: str) -> dict[str, Any]:
    """{name, logo_url, support_email, support_phone, social_links}; missing parts are None/{}."""
    tenant_id = (tenant_id or "").strip()
    if not tenant_id:
        return {}
    config = _website(tenant_id)
    return {
        "name": gym_name(tenant_id),
        "logo_url": media_url(getattr(config, "logo_url", None)) or media_url(getattr(config, "footer_logo", None)),
        "support_email": (getattr(config, "support_email", None) or "").strip() or None,
        "support_phone": (getattr(config, "support_phone", None) or "").strip() or None,
        "social_links": _social_links(getattr(config, "social_links", None)),
    }
