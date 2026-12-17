"""Schemas for the trainer-facing portal APIs (app/api/trainer.py).

Read-only in phase 1: listing clients, the trainer's own slot calendar, and the
client roster of a slot. All scoped to the authenticated trainer's tenant.
"""
from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from typing import List, Optional
from uuid import UUID

from pydantic import BaseModel

from app.schemas.transactions import PaginationMeta


class ClientResponse(BaseModel):
    """A gym client/member as a trainer sees them (contact details included).

    joined_date / gym_user_type / has_waiver / has_joining_fee are enriched by the
    clients list; on the roster they fall back to their defaults.
    """

    id: UUID
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    avatar: Optional[str] = None
    gender: Optional[str] = None
    can_book_online: Optional[bool] = None
    # When the client joined the gym (users.created_at).
    joined_date: Optional[date] = None
    # The client's gym user type ({"id", "name"}), set by staff in the admin.
    # Only present when the gym has client types enabled (gym_config.client_types).
    gym_user_type: Optional[dict[str, str]] = None
    # Whether the client has a waiver signature / a settled joining fee.
    has_waiver: bool = False
    has_joining_fee: bool = False

    class Config:
        from_attributes = True


class ClientsListResponse(BaseModel):
    success: bool = True
    message: str = "Clients fetched successfully"
    # "all" tenant clients, or "mine" (assigned to this trainer).
    scope: str = "all"
    data: List[ClientResponse]
    count: int
    pagination: Optional[PaginationMeta] = None


class TrainerSlotResponse(BaseModel):
    """One class/slot the trainer teaches, with live occupancy."""

    id: UUID
    title: Optional[str] = None
    class_date: Optional[date] = None
    start_time: Optional[time] = None
    end_time: Optional[time] = None
    booking_type: Optional[str] = None
    price: Optional[Decimal] = None
    status: Optional[str] = None
    audience: Optional[str] = None
    # Program/location of the slot (so the app can scope + tell private from semi).
    location_id: Optional[UUID] = None
    program_id: Optional[int] = None
    program_name: Optional[str] = None
    training_mode: Optional[str] = None
    # Live counts (not the denormalized columns).
    capacity: Optional[int] = None  # None => unlimited
    booked: int = 0
    waiting: int = 0
    fully_booked: bool = False


class TrainerSlotsResponse(BaseModel):
    success: bool = True
    message: str = "Slots fetched successfully"
    data: List[TrainerSlotResponse]
    count: int


class ClientPackageResponse(BaseModel):
    """One of a client's packages the trainer can spend when booking for them.

    `id` is the user_package_purchase_id the booking endpoint expects.
    """

    id: UUID
    package_name: Optional[str] = None
    session_type: Optional[str] = None
    is_unlimited: bool = False
    sessions_remaining: Optional[int] = None
    total_sessions: Optional[int] = None
    expire_at: Optional[datetime] = None


class ClientPackagesListResponse(BaseModel):
    success: bool = True
    message: str = "Packages fetched successfully"
    client_id: UUID
    data: List[ClientPackageResponse]
    count: int


class RosterEntry(BaseModel):
    booking_id: UUID
    booking_ref: Optional[str] = None
    status: str
    # Attendance: None = unmarked, True = showed, False = no-show.
    show: Optional[bool] = None
    seat_id: Optional[str] = None
    payment_mode: Optional[str] = None
    waiting_position: Optional[int] = None
    client: ClientResponse


class RosterResponse(BaseModel):
    success: bool = True
    message: str = "Roster fetched successfully"
    class_id: UUID
    data: List[RosterEntry]
    count: int


# --------------------------------------------------------------------- writes


class AssignClientResponse(BaseModel):
    success: bool = True
    message: str = "Client assigned"
    # True when newly assigned, False when it was already assigned (idempotent).
    created: bool


class TrainerBookingRequest(BaseModel):
    client_id: UUID
    class_id: UUID
    # The client's package sale id (payment is package-only for trainer bookings).
    user_package_purchase_id: UUID
    seat_id: Optional[str] = None
    notes: Optional[str] = None


class TrainerBookingResult(BaseModel):
    booking_id: UUID
    booking_ref: Optional[str] = None
    client_id: UUID
    status: str
    payment_mode: Optional[str] = None
    sessions_deducted: int = 0
    waiting_position: Optional[int] = None


class TrainerBookingResponse(BaseModel):
    success: bool = True
    message: str = "Booking created"
    data: TrainerBookingResult


class TrainerCancelRequest(BaseModel):
    reason: Optional[str] = None


class TrainerCancelResult(BaseModel):
    booking_id: UUID
    status: str
    promoted_booking_id: Optional[UUID] = None


class TrainerCancelResponse(BaseModel):
    success: bool = True
    message: str = "Booking cancelled"
    data: TrainerCancelResult


class SlotCreateRequest(BaseModel):
    program_id: int
    class_date: date
    start_time: time
    end_time: Optional[time] = None
    title: Optional[str] = None
    price: Optional[Decimal] = None
    max_bookings: int = 1


class SlotCreateResponse(BaseModel):
    success: bool = True
    message: str = "Slot created"
    data: TrainerSlotResponse


class PayrollLineResponse(BaseModel):
    """One amount behind a pay period (e.g. a class taught), with its rate/qty."""

    work_date: Optional[date] = None
    line_type: str
    description: str
    class_id: Optional[UUID] = None
    quantity: Decimal
    rate: Decimal
    amount: Decimal

    class Config:
        from_attributes = True


class PayrollPeriodResponse(BaseModel):
    """A trainer's pay for one period (an approved/paid payroll run)."""

    run_id: UUID
    period_start: date
    period_end: date
    run_status: str  # approved | paid
    item_status: str  # unpaid | paid
    currency: Optional[str] = None
    earnings: Decimal
    adjustments: Decimal
    total: Decimal
    paid_at: Optional[datetime] = None
    lines: List[PayrollLineResponse] = []


class PayrollListResponse(BaseModel):
    success: bool = True
    message: str = "Payroll fetched successfully"
    currency: Optional[str] = None
    data: List[PayrollPeriodResponse]
    count: int
