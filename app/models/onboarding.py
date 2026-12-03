"""Client onboarding: the gym's waiver (versions + signatures) and the joining fee.

Mirrors fitnez_main_backend app/models/clients/onboarding.py (schema in its
tasks/sql/tenant.sql). Optional per gym (gym_config.client_onboarding).
"""
import uuid

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, Numeric, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.sql import func

from app.core.db.session import Base


class WaiverVersion(Base):
    __tablename__ = "waiver_versions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(String(50), nullable=False, index=True)
    version = Column(Integer, nullable=False)
    title = Column(String(200), nullable=False)
    body = Column(Text, nullable=False)
    questions = Column(JSONB, nullable=False, default=list)  # [{id, text, type, required}]
    is_active = Column(Boolean, nullable=False, default=True)
    published_by = Column(UUID(as_uuid=True), nullable=True)
    published_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class WaiverSignature(Base):
    __tablename__ = "waiver_signatures"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(String(50), nullable=False, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    waiver_version_id = Column(UUID(as_uuid=True), ForeignKey("waiver_versions.id"), nullable=False)
    version = Column(Integer, nullable=False)
    full_name = Column(String(200), nullable=False)
    signature_type = Column(String(10), nullable=False, default="typed")  # typed | drawn
    signature_data = Column(JSONB, nullable=True)
    answers = Column(JSONB, nullable=False, default=dict)
    emergency_contact = Column(JSONB, nullable=True)
    photo_consent = Column(Boolean, nullable=False, default=False)
    signed_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    channel = Column(String(10), nullable=False, default="app")  # app | desk
    recorded_by = Column(UUID(as_uuid=True), nullable=True)
    ip_address = Column(String(64), nullable=True)
    user_agent = Column(Text, nullable=True)


class ClientJoiningFee(Base):
    """One per client: paid (linked to its sale) or waived by staff."""

    __tablename__ = "client_joining_fees"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(String(50), nullable=False, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True)
    status = Column(String(10), nullable=False)  # paid | waived
    amount = Column(Numeric(10, 2), nullable=False, default=0)
    currency = Column(String(3), nullable=True)
    sale_id = Column(UUID(as_uuid=True), ForeignKey("sales.id", ondelete="SET NULL"), nullable=True)
    payment_source = Column(String(32), nullable=True)  # wallet | gateway | cash
    note = Column(Text, nullable=True)
    created_by = Column(UUID(as_uuid=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
