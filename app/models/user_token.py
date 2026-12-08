"""Read/write mapping for the shared master-DB ``user_tokens`` table.

The table is owned and created by the authentication service (same master DB);
this client service only maps a model to it for the OTP fallback store, so there
is NO schema change here. The failed-attempt counter for brute-force protection
is kept inside the existing ``meta`` JSONB column, not a new column.
"""
from __future__ import annotations

import enum

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Enum,
    String,
    TIMESTAMP,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB

from app.core.db.session import Base


class TokenTypeEnum(str, enum.Enum):
    """Mirrors the auth service's ``token_type_enum`` DB type (do not reorder)."""

    invite = "invite"
    password_reset = "password_reset"
    otp = "otp"
    email_verification = "email_verification"


class UserToken(Base):
    __tablename__ = "user_tokens"

    id = Column(BigInteger, primary_key=True, index=True)
    user_id = Column(String(100), nullable=False, index=True)
    organization_id = Column(String(100), nullable=False, index=True)
    email = Column(String(255), nullable=False, index=True)
    token_type = Column(Enum(TokenTypeEnum, name="token_type_enum"), nullable=False)
    token = Column(String(255), nullable=False, unique=True, index=True)
    otp_code = Column(String(12), nullable=True)
    # Extra payload; here it holds {"attempts": int, "purpose": str}.
    meta = Column(JSONB, nullable=True)
    expires_at = Column(TIMESTAMP(timezone=True), nullable=False)
    is_used = Column(Boolean, nullable=False, default=False)
    used_at = Column(TIMESTAMP(timezone=True), nullable=True)
    created_at = Column(TIMESTAMP(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
