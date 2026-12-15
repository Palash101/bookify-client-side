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
    ClientResponse,
    ClientsListResponse,
    RosterEntry,
    RosterResponse,
    TrainerSlotResponse,
    TrainerSlotsResponse,
)
from app.schemas.transactions import build_pagination
from app.services.trainer_portal_service import TrainerPortalService

router = APIRouter()


@router.get("/clients", response_model=ClientsListResponse)
def list_clients(
    scope: str = Query("all", description="all = every client in the gym; mine = assigned to me"),
    search: Optional[str] = Query(None, description="Search by name or email"),
    sort_by: Optional[str] = Query(None, description="Sort by: name (default), created_at"),
    sort_order: str = Query("asc", description="asc or desc"),
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    current_user: User = Depends(get_current_trainer),
    db: Session = Depends(get_db),
):
    """List the gym's clients, or just the ones assigned to the calling trainer."""
    normalized_scope = "mine" if str(scope).strip().lower() == "mine" else "all"
    if normalized_scope == "mine":
        clients, total = TrainerPortalService.list_my_clients(
            db,
            tenant_id=current_user.tenant_id,
            trainer_id=current_user.id,
            search=search,
            sort_by=sort_by,
            sort_order=sort_order,
            page=page,
            limit=limit,
        )
    else:
        clients, total = TrainerPortalService.list_clients(
            db,
            tenant_id=current_user.tenant_id,
            search=search,
            sort_by=sort_by,
            sort_order=sort_order,
            page=page,
            limit=limit,
        )
    return {
        "success": True,
        "message": "Clients fetched successfully",
        "scope": normalized_scope,
        "data": [ClientResponse.model_validate(c) for c in clients],
        "count": len(clients),
        "pagination": build_pagination(page, limit, total),
    }


@router.get("/calendar", response_model=TrainerSlotsResponse)
def my_calendar(
    from_date: Optional[str] = Query(None, alias="from", description="YYYY-MM-DD (inclusive)"),
    to_date: Optional[str] = Query(None, alias="to", description="YYYY-MM-DD (inclusive)"),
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
