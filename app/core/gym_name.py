"""The gym's display name (master ``organizations.name``), for outgoing emails.

Events for members (``client.*``) carry it as ``data.gym_name`` so the activities
worker can send login codes and booking emails from "<Gym name>" instead of a
generic sender. Kept for a few minutes per gym: a rename shows up shortly after.
"""
from __future__ import annotations

import threading
import time
from typing import Optional

from app.core.db.master_db import SessionLocal
from app.core.logging import get_logger
from app.models.master_org import Organization

log = get_logger(__name__)

_TTL_SECONDS = 300
_cache: dict[str, tuple[float, Optional[str]]] = {}
_lock = threading.Lock()


def gym_name(tenant_id: str) -> Optional[str]:
    """The gym's name, or None when unknown (the email then uses the default sender)."""
    tenant_id = (tenant_id or "").strip()
    if not tenant_id:
        return None
    now = time.monotonic()
    with _lock:
        hit = _cache.get(tenant_id)
    if hit and now - hit[0] < _TTL_SECONDS:
        return hit[1]
    try:
        with SessionLocal() as db:
            row = db.query(Organization.name).filter(Organization.organization_id == tenant_id).first()
        name = (row[0] or "").strip() or None if row else None
    except Exception:  # a lookup failure must never stop the event
        log.warning("gym_name_lookup_failed tenant_id=%s", tenant_id, exc_info=True)
        return hit[1] if hit else None
    with _lock:
        _cache[tenant_id] = (now, name)
    return name
