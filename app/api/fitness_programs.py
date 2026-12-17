from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.db.session import get_db
from app.dependencies import get_current_tenant_id
from app.schemas.fitness_program import FitnessProgramsListResponse
from app.schemas.transactions import build_pagination
from app.services.fitness_programs_service.fitness_programs_service import FitnessProgramsService
import uuid


router = APIRouter()


@router.get(
    "/locations/{location_id}/training-programs",
    response_model=FitnessProgramsListResponse,
)
def get_training_programs_for_location(
    location_id: uuid.UUID,
    search: Optional[str] = Query(None, description="Search programs by name"),
    sort_by: Optional[str] = Query(
        None, description="Sort by: name, created_at, display_position"
    ),
    sort_order: str = Query(
        "asc", description="Sort direction: asc or desc"
    ),
    include_private: bool = Query(
        False,
        description="Include private (staff/trainer-booked one-to-one) programs. "
        "Trainer-facing; members get the filtered list.",
    ),
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    tenant_id: str = Depends(get_current_tenant_id),
    db: Session = Depends(get_db),
):
    """
    Location-scoped training programs.
    Route: /api/v1/locations/{location_id}/training-programs
    """
    programs, total = FitnessProgramsService.list_programs(
        db,
        tenant_id=tenant_id,
        location_id=location_id,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
        only_active=True,
        include_private=include_private,
        page=page,
        limit=limit,
    )

    return {
        "success": True,
        "message": "Training programs fetched successfully",
        "data": programs,
        "count": len(programs),
        "pagination": build_pagination(page, limit, total),
    }
