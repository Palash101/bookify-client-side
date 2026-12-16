"""The member's gym client type (e.g. Private, Semi-private), set by staff in the admin.

Types live in ``gym_user_types`` and ``users.gym_user_type_id`` (admin backend owns both).
The member app uses the type to choose which programs to show. It is only reported while
the gym has client types switched on (``gym_config.client_types.enabled``).
Packages can be for one type too (``packages.gym_user_type_id``, null = everyone).
Every lookup is matched on the gym (tenant), so another gym's type never shows.
"""
import logging
from typing import Any, Dict, Iterable, Optional

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

log = logging.getLogger(__name__)

_TYPE_OF_USER = text(
    """
    SELECT t.id, t.name
    FROM users u
    JOIN gym_user_types t ON t.id = u.gym_user_type_id
    WHERE u.id = CAST(:user_id AS uuid) AND t.tenant_id = :tenant_id
    """
)


def client_types_enabled(cfg: Any) -> bool:
    section = getattr(cfg, "client_types", None)
    if section is None:
        section = (getattr(cfg, "model_extra", None) or {}).get("client_types")
    if isinstance(section, dict):
        return bool(section.get("enabled"))
    return bool(getattr(section, "enabled", False))


def gym_user_type(db: Session, tenant_id: str, user_id, cfg: Any) -> Optional[dict]:
    """``{"id", "name"}`` of the member's type, or None (switched off, none set, or a
    tenant database that doesn't have client types yet)."""
    if not client_types_enabled(cfg):
        return None
    try:
        # A savepoint, so a database without the table/column doesn't spoil the session.
        with db.begin_nested():
            row = db.execute(_TYPE_OF_USER, {"user_id": str(user_id), "tenant_id": str(tenant_id)}).first()
    except SQLAlchemyError:
        log.warning("gym user type unavailable for user %s", user_id, exc_info=True)
        return None
    return {"id": str(row.id), "name": row.name} if row else None


_TYPES_OF_USERS = text(
    """
    SELECT u.id AS user_id, t.id, t.name
    FROM users u
    JOIN gym_user_types t ON t.id = u.gym_user_type_id
    WHERE u.id = ANY(CAST(:user_ids AS uuid[])) AND t.tenant_id = :tenant_id
    """
)


def gym_user_types(db: Session, tenant_id: str, user_ids: Iterable, cfg: Any) -> Dict[str, dict]:
    """``{user_id (str): {"id", "name"}}`` of each member's type. Users without a type are
    left out. Empty while client types are switched off, or on a tenant database without
    client types yet. Batched for a page of users (no N+1)."""
    ids = [str(i) for i in user_ids if i is not None]
    if not ids or not client_types_enabled(cfg):
        return {}
    try:
        # A savepoint, so a database without the table/column doesn't spoil the session.
        with db.begin_nested():
            rows = db.execute(_TYPES_OF_USERS, {"tenant_id": str(tenant_id), "user_ids": ids}).all()
    except SQLAlchemyError:
        log.warning("gym user types unavailable for tenant %s", tenant_id, exc_info=True)
        return {}
    return {str(r.user_id): {"id": str(r.id), "name": r.name} for r in rows}


_TYPES_OF_PACKAGES = text(
    """
    SELECT p.id AS package_id, t.id, t.name
    FROM packages p
    JOIN gym_user_types t ON t.id = p.gym_user_type_id AND t.tenant_id = p.tenant_id
    WHERE p.tenant_id = :tenant_id AND p.id = ANY(CAST(:package_ids AS uuid[]))
    """
)


def package_types(db: Session, tenant_id: str, package_ids: Iterable, cfg: Any) -> Dict[str, dict]:
    """``{package_id (str): {"id", "name"}}`` for the packages limited to a client type.
    Packages for everyone are left out. Empty while client types are switched off, or on
    a tenant database without client types yet."""
    ids = [str(i) for i in package_ids if i is not None]
    if not ids or not client_types_enabled(cfg):
        return {}
    try:
        with db.begin_nested():
            rows = db.execute(_TYPES_OF_PACKAGES, {"tenant_id": str(tenant_id), "package_ids": ids}).all()
    except SQLAlchemyError:
        log.warning("package user types unavailable for tenant %s", tenant_id, exc_info=True)
        return {}
    return {str(r.package_id): {"id": str(r.id), "name": r.name} for r in rows}
