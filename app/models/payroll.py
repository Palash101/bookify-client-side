"""Read-only mappings of the shared payroll tables (owned by the staff backend).

The trainer portal only reads these to show a trainer their own pay. Writes
(creating runs, approving, marking paid) stay in the staff backend. Columns are
a subset — just what the trainer-facing endpoint needs.

Status values (set by the staff backend):
  payroll_runs.status  : draft -> approved -> paid   (locked once approved)
  payroll_items.status : unpaid | paid
"""
from datetime import date, datetime
from decimal import Decimal
from typing import List, Optional
import uuid

from sqlalchemy import Date, DateTime, ForeignKey, Numeric, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from sqlalchemy import Column

from app.core.db.session import Base

# Runs a trainer is allowed to see (never a still-changing draft).
TRAINER_VISIBLE_RUN_STATUSES = ("approved", "paid")


class PayrollRun(Base):
    __tablename__ = "payroll_runs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(String(50), nullable=False, index=True)
    period_start = Column(Date, nullable=False)
    period_end = Column(Date, nullable=False)
    status = Column(String(16), nullable=False, default="draft")
    currency = Column(String(10), nullable=True)
    created_at = Column(DateTime(timezone=True))


class PayrollItem(Base):
    __tablename__ = "payroll_items"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(String(50), nullable=False, index=True)
    run_id = Column(UUID(as_uuid=True), ForeignKey("payroll_runs.id"), nullable=False)
    user_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    earnings = Column(Numeric(14, 2), nullable=False, default=0)
    adjustments = Column(Numeric(14, 2), nullable=False, default=0)
    total = Column(Numeric(14, 2), nullable=False, default=0)
    status = Column(String(16), nullable=False, default="unpaid")
    paid_at = Column(DateTime(timezone=True), nullable=True)

    run = relationship("PayrollRun", lazy="joined")
    lines = relationship(
        "PayrollLine",
        primaryjoin="PayrollItem.id == PayrollLine.item_id",
        order_by="PayrollLine.work_date",
        viewonly=True,
        lazy="selectin",
    )


class PayrollLine(Base):
    __tablename__ = "payroll_lines"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(String(50), nullable=False, index=True)
    item_id = Column(UUID(as_uuid=True), ForeignKey("payroll_items.id"), nullable=False, index=True)
    user_id = Column(UUID(as_uuid=True), nullable=False)
    line_type = Column(String(20), nullable=False)
    class_id = Column(UUID(as_uuid=True), nullable=True)
    work_date = Column(Date, nullable=True)
    description = Column(String(255), nullable=False)
    quantity = Column(Numeric(10, 2), nullable=False, default=1)
    rate = Column(Numeric(12, 2), nullable=False, default=0)
    amount = Column(Numeric(14, 2), nullable=False)
