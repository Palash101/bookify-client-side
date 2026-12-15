"""Schemas for the trainer-facing portal APIs (app/api/trainer.py).

Read-only in phase 1: listing clients, the trainer's own slot calendar, and the
client roster of a slot. All scoped to the authenticated trainer's tenant.
"""
from __future__ import annotations

from datetime import date, time
from decimal import Decimal
from typing import List, Optional
from uuid import UUID

from pydantic import BaseModel

from app.schemas.transactions import PaginationMeta


class ClientResponse(BaseModel):
    """A gym client/member as a trainer sees them (contact details included)."""

    id: UUID
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    avatar: Optional[str] = None
    gender: Optional[str] = None
    can_book_online: Optional[bool] = None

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
