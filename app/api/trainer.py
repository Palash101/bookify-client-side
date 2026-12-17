"""Trainer-facing portal APIs (mounted at /trainer).

Every route is gated to trainer-role users by get_current_trainer, and every
query is scoped to the trainer's own tenant. Routes that read another user's
data (a slot's roster) are additionally scoped to slots the trainer teaches.

Phase 1 is read-only: list clients, the trainer's slot calendar, and a slot's
roster. Booking/cancelling on behalf of a client and creating slots come later.
"""
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.db.session import get_db
from app.dependencies import get_current_trainer
from app.models.user import User
from app.schemas.trainer_portal import (
    AssignClientResponse,
    ClientPackageResponse,
    ClientPackagesListResponse,
    ClientResponse,
    ClientsListResponse,
    PayrollLineResponse,
    PayrollListResponse,
    PayrollPeriodResponse,
    RosterEntry,
    RosterResponse,
    SlotCreateRequest,
    SlotCreateResponse,
    TrainerBookingRequest,
    TrainerBookingResponse,
    TrainerBookingResult,
    TrainerCancelRequest,
    TrainerCancelResponse,
    TrainerCancelResult,
    TrainerSlotResponse,
    TrainerSlotsResponse,
)
from app.schemas.transactions import build_pagination
from app.api.class_bookings import _persist_booking_write
from app.services import gym_user_type_service
from app.services.bookings_service import BookingsService
from app.services.gym_config_service import GymConfigService
from app.services.trainer_portal_service import TrainerPortalService

router = APIRouter()


def _client_response(client: User, extra: dict) -> ClientResponse:
    """Build a ClientResponse from the User row plus enrichment (type, onboarding)."""
    return ClientResponse(
        id=client.id,
        first_name=client.first_name,
        last_name=client.last_name,
        email=client.email,
        phone=client.phone,
        avatar=client.avatar,
        gender=(client.gender.value if hasattr(client.gender, "value") else client.gender),
        can_book_online=client.can_book_online,
        joined_date=(client.created_at.date() if client.created_at is not None else None),
        gym_user_type=extra.get("gym_user_type"),
        has_waiver=bool(extra.get("has_waiver")),
        has_joining_fee=bool(extra.get("has_joining_fee")),
    )


@router.get("/clients", response_model=ClientsListResponse)
def list_clients(
    scope: str = Query("all", description="all = every client in the gym; mine = assigned to me"),
    search: Optional[str] = Query(None, description="Search by name or email"),
    sort_by: Optional[str] = Query(None, description="Sort by: name (default), created_at"),
    sort_order: str = Query("asc", description="asc or desc"),
    has_waiver: Optional[bool] = Query(None, description="Filter by waiver signed (true/false)"),
    has_joining_fee: Optional[bool] = Query(
        None, description="Filter by joining fee settled — paid or waived (true/false)"
    ),
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    current_user: User = Depends(get_current_trainer),
    db: Session = Depends(get_db),
):
    """List the gym's clients, or just the ones assigned to the calling trainer."""
    normalized_scope = "mine" if str(scope).strip().lower() == "mine" else "all"
    common = dict(
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
        has_waiver=has_waiver,
        has_joining_fee=has_joining_fee,
        page=page,
        limit=limit,
    )
    if normalized_scope == "mine":
        clients, total = TrainerPortalService.list_my_clients(
            db, tenant_id=current_user.tenant_id, trainer_id=current_user.id, **common
        )
    else:
        clients, total = TrainerPortalService.list_clients(
            db, tenant_id=current_user.tenant_id, **common
        )
    enrichment = TrainerPortalService.enrich_clients(
        db, tenant_id=current_user.tenant_id, users=clients
    )
    # Gym user type (Private/Semi-private) — only when the gym has client types enabled.
    cfg = GymConfigService.get_gym_config(db, str(current_user.tenant_id))
    types = gym_user_type_service.gym_user_types(
        db, str(current_user.tenant_id), [c.id for c in clients], cfg
    )
    for c in clients:
        t = types.get(str(c.id))
        if t:
            enrichment.setdefault(c.id, {})["gym_user_type"] = t
    return {
        "success": True,
        "message": "Clients fetched successfully",
        "scope": normalized_scope,
        "data": [_client_response(c, enrichment.get(c.id, {})) for c in clients],
        "count": len(clients),
        "pagination": build_pagination(page, limit, total),
    }


@router.get("/calendar", response_model=TrainerSlotsResponse)
def my_calendar(
    from_date: Optional[str] = Query(None, alias="from", description="YYYY-MM-DD (inclusive)"),
    to_date: Optional[str] = Query(None, alias="to", description="YYYY-MM-DD (inclusive)"),
    location_id: Optional[UUID] = Query(None, description="Only slots at this location"),
    current_user: User = Depends(get_current_trainer),
    db: Session = Depends(get_db),
):
    """The trainer's own slots in a date range, with live occupancy."""
    from datetime import date as _date

    def _parse(value: Optional[str]) -> Optional[_date]:
        if not value:
            return None
        try:
            return _date.fromisoformat(value.strip())
        except ValueError:
            from fastapi import HTTPException, status as http_status

            raise HTTPException(
                status_code=http_status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Dates must be YYYY-MM-DD.",
            )

    slots = TrainerPortalService.my_slots(
        db,
        tenant_id=current_user.tenant_id,
        trainer_id=current_user.id,
        start_date=_parse(from_date),
        end_date=_parse(to_date),
        location_id=location_id,
    )
    return {
        "success": True,
        "message": "Slots fetched successfully",
        "data": [TrainerSlotResponse.model_validate(s) for s in slots],
        "count": len(slots),
    }


@router.get("/slots/{class_id}/bookings", response_model=RosterResponse)
def slot_roster(
    class_id: UUID,
    current_user: User = Depends(get_current_trainer),
    db: Session = Depends(get_db),
):
    """The client roster of a slot the trainer teaches (404 otherwise)."""
    roster = TrainerPortalService.class_roster(
        db,
        tenant_id=current_user.tenant_id,
        trainer_id=current_user.id,
        class_id=class_id,
    )
    return {
        "success": True,
        "message": "Roster fetched successfully",
        "class_id": class_id,
        "data": [
            RosterEntry(
                booking_id=r["booking_id"],
                booking_ref=r["booking_ref"],
                status=r["status"],
                show=r["show"],
                seat_id=r["seat_id"],
                payment_mode=r["payment_mode"],
                waiting_position=r["waiting_position"],
                client=ClientResponse.model_validate(r["client"]),
            )
            for r in roster
        ],
        "count": len(roster),
    }


@router.get("/clients/{client_id}/packages", response_model=ClientPackagesListResponse)
def client_packages(
    client_id: UUID,
    current_user: User = Depends(get_current_trainer),
    db: Session = Depends(get_db),
):
    """A client's active packages the trainer can spend when booking for them.

    Each entry's id is the user_package_purchase_id the booking endpoint needs.
    """
    client = TrainerPortalService.get_tenant_client(
        db, tenant_id=current_user.tenant_id, client_id=client_id
    )
    packages = TrainerPortalService.list_client_packages(
        db, tenant_id=current_user.tenant_id, client=client
    )
    return {
        "success": True,
        "message": "Packages fetched successfully",
        "client_id": client_id,
        "data": [ClientPackageResponse(**p) for p in packages],
        "count": len(packages),
    }


@router.get("/payroll", response_model=PayrollListResponse)
def my_payroll(
    current_user: User = Depends(get_current_trainer),
    db: Session = Depends(get_db),
):
    """The calling trainer's own pay, one entry per approved/paid period.

    Draft (still-calculating) periods are not shown. Each period carries its
    totals and the line breakdown behind them.
    """
    items = TrainerPortalService.list_payroll(
        db, tenant_id=current_user.tenant_id, trainer_id=current_user.id
    )
    periods = [
        PayrollPeriodResponse(
            run_id=it.run_id,
            period_start=it.run.period_start,
            period_end=it.run.period_end,
            run_status=it.run.status,
            item_status=it.status,
            currency=it.run.currency,
            earnings=it.earnings,
            adjustments=it.adjustments,
            total=it.total,
            paid_at=it.paid_at,
            lines=[
                PayrollLineResponse.model_validate(ln) for ln in (it.lines or [])
            ],
        )
        for it in items
    ]
    return {
        "success": True,
        "message": "Payroll fetched successfully",
        "currency": periods[0].currency if periods else None,
        "data": periods,
        "count": len(periods),
    }


# --------------------------------------------------------------------- writes


@router.post("/clients/{client_id}/assign", response_model=AssignClientResponse)
def assign_client_to_self(
    client_id: UUID,
    current_user: User = Depends(get_current_trainer),
    db: Session = Depends(get_db),
):
    """Assign a gym client to the calling trainer (idempotent)."""
    created = TrainerPortalService.assign_client(
        db,
        tenant_id=current_user.tenant_id,
        trainer_id=current_user.id,
        client_id=client_id,
        created_by=current_user.id,
    )
    return {
        "success": True,
        "message": "Client assigned" if created else "Client was already assigned to you",
        "created": created,
    }


@router.post("/slots", response_model=SlotCreateResponse)
def create_slot(
    body: SlotCreateRequest,
    current_user: User = Depends(get_current_trainer),
    db: Session = Depends(get_db),
):
    """Create a personal slot taught by the calling trainer."""
    gym_class = TrainerPortalService.create_slot(
        db,
        tenant_id=current_user.tenant_id,
        trainer=current_user,
        program_id=body.program_id,
        class_date=body.class_date,
        start_time=body.start_time,
        end_time=body.end_time,
        title=body.title,
        price=body.price,
        max_bookings=body.max_bookings,
    )
    return {
        "success": True,
        "message": "Slot created",
        "data": TrainerSlotResponse(
            id=gym_class.id,
            title=gym_class.title,
            class_date=gym_class.class_date,
            start_time=gym_class.start_time,
            end_time=gym_class.end_time,
            booking_type=gym_class.booking_type,
            price=gym_class.price,
            status=gym_class.status,
            audience=gym_class.audience,
            program_id=gym_class.training_programme_id,
            capacity=TrainerPortalService._capacity(gym_class),
            booked=0,
            waiting=0,
            fully_booked=False,
        ),
    }


@router.post("/bookings", response_model=TrainerBookingResponse)
def book_for_client(
    body: TrainerBookingRequest,
    current_user: User = Depends(get_current_trainer),
    db: Session = Depends(get_db),
):
    """Book a client into a slot the trainer teaches (package payment only)."""
    client = TrainerPortalService.get_tenant_client(
        db, tenant_id=current_user.tenant_id, client_id=body.client_id
    )
    # The trainer may only book into their own slots.
    TrainerPortalService.assert_my_class(
        db, tenant_id=current_user.tenant_id, trainer_id=current_user.id, class_id=body.class_id
    )
    actor_note = f"Booked by trainer {current_user.id}"
    notes = f"{actor_note} — {body.notes.strip()}" if body.notes and body.notes.strip() else actor_note

    # _persist_booking_write runs the write then commits (and maps DB conflicts),
    # the same wrapper the member booking endpoints use.
    booking, _wallet_txn = _persist_booking_write(
        db,
        lambda: BookingsService.create(
            db,
            current_user.tenant_id,
            client,
            body.class_id,
            "package",
            body.user_package_purchase_id,
            body.seat_id,
            notes,
            on_behalf=True,
        ),
    )
    return {
        "success": True,
        "message": "Booking created",
        "data": TrainerBookingResult(
            booking_id=booking.id,
            booking_ref=booking.booking_ref,
            client_id=client.id,
            status=booking.status.value if hasattr(booking.status, "value") else str(booking.status),
            payment_mode=booking.payment_mode,
            sessions_deducted=int(booking.sessions_deducted or 0),
            waiting_position=booking.waiting_position,
        ),
    }


@router.post("/bookings/{booking_id}/cancel", response_model=TrainerCancelResponse)
def cancel_for_client(
    booking_id: UUID,
    body: TrainerCancelRequest,
    current_user: User = Depends(get_current_trainer),
    db: Session = Depends(get_db),
):
    """Cancel a booking in a slot the trainer teaches."""
    booking = TrainerPortalService.assert_my_booking(
        db, tenant_id=current_user.tenant_id, trainer_id=current_user.id, booking_id=booking_id
    )
    cancelled, promoted = _persist_booking_write(
        db,
        lambda: BookingsService.cancel(
            db,
            current_user.tenant_id,
            current_user,
            booking.class_id,
            booking_id,
            body.reason,
            on_behalf=True,
        ),
    )
    return {
        "success": True,
        "message": "Booking cancelled",
        "data": TrainerCancelResult(
            booking_id=cancelled.id,
            status=cancelled.status.value if hasattr(cancelled.status, "value") else str(cancelled.status),
            promoted_booking_id=(promoted.id if promoted is not None else None),
        ),
    }
