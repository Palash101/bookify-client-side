"""The member's gym client type (e.g. Private, Semi-private), set by staff in the admin.

Types live in ``gym_user_types`` and ``users.gym_user_type_id`` (admin backend owns both).
The member app uses the type to choose which programs to show. It is only reported while
the gym has client types switched on (``gym_config.client_types.enabled``).
"""
import logging
from typing import Any, Optional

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
