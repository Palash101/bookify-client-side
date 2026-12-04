"""
Fixed-window rate limits for the public auth endpoints.

Counters live in Redis (shared by every instance); when Redis is off they fall back
to this process's memory. Going over a limit raises 429 with Retry-After.
"""
from __future__ import annotations

import hashlib
import logging
import time
from threading import Lock
from typing import Dict, Optional, Tuple

from fastapi import HTTPException, Request, status

from app.core.redis.cache import apply_prefix
from app.core.redis.client import get_redis_client
from app.core.settings import settings

log = logging.getLogger(__name__)

TOO_MANY = "Too many attempts. Please wait a few minutes and try again."

_memory: Dict[str, Tuple[int, float]] = {}
_lock = Lock()


def client_ip(request: Request) -> str:
    """
    The caller's IP. Each trusted proxy appends the address it received the request
    from to X-Forwarded-For, so the entry TRUSTED_PROXY_HOPS from the end is the one
    the client can't forge.
    """
    hops = max(0, int(settings.TRUSTED_PROXY_HOPS))
    forwarded = request.headers.get("x-forwarded-for")
    if hops and forwarded:
        parts = [p.strip() for p in forwarded.split(",") if p.strip()]
        if parts:
            return parts[-hops] if len(parts) >= hops else parts[0]
    return request.client.host if request.client else "unknown"


def _key(bucket: str, identity: str) -> str:
    digest = hashlib.sha256(identity.strip().lower().encode("utf-8")).hexdigest()[:32]
    return apply_prefix(f"rl:{bucket}:{digest}")


def _hit(key: str, window: int) -> Tuple[int, int]:
    """Count one hit; returns (hits in this window, seconds until it resets)."""
    client = get_redis_client()
    if client is not None:
        try:
            pipe = client.pipeline()
            pipe.incr(key)
            pipe.ttl(key)
            count, ttl = pipe.execute()
            if ttl is None or ttl < 0:
                # First hit of the window (or a counter left without TTL): start it.
                client.expire(key, window)
                ttl = window
            return int(count), int(ttl)
        except Exception:
            log.warning("rate_limit_redis_failed; using memory", exc_info=True)

    now = time.time()
    with _lock:
        count, reset_at = _memory.get(key, (0, now + window))
        if reset_at <= now:
            count, reset_at = 0, now + window
        count += 1
        _memory[key] = (count, reset_at)
        if len(_memory) > 10_000:
            for k in [k for k, (_, r) in _memory.items() if r <= now]:
                del _memory[k]
        return count, max(1, int(reset_at - now))


def limit(bucket: str, identity: Optional[str], max_hits: int) -> None:
    """Count a hit for (bucket, identity); 429 once it goes over max_hits."""
    if not settings.AUTH_RATE_LIMIT_ENABLED or not identity or max_hits <= 0:
        return
    window = max(1, int(settings.AUTH_RATE_LIMIT_WINDOW_SECONDS))
    count, retry_after = _hit(_key(bucket, identity), window)
    if count > max_hits:
        log.warning("auth_rate_limited bucket=%s count=%s", bucket, count)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=TOO_MANY,
            headers={"Retry-After": str(retry_after)},
        )


def limit_auth(request: Request, email: Optional[str] = None) -> None:
    """Per-IP limit for every auth call, plus a per-email limit when one is given."""
    limit("auth-ip", client_ip(request), settings.AUTH_RATE_LIMIT_PER_IP)
    if email:
        limit("auth-email", email, settings.AUTH_RATE_LIMIT_PER_EMAIL)


def reset_memory() -> None:
    """Tests: forget the in-memory counters."""
    with _lock:
        _memory.clear()
