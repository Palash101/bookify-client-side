"""The gym's waiver for members: read it, sign it, see the signed copy.

Only when the gym enables it (gym_config.client_onboarding.waiver) and has published a
version (dashboard: Settings -> Waiver).
"""
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.db.session import get_db
from app.dependencies import get_current_active_user, get_gym_config_for_active_user
from app.models.user import User
from app.schemas.gym_config_value import GymConfigValue
from app.services import onboarding_service

router = APIRouter()


class SignWaiverRequest(BaseModel):
    full_name: str = Field(..., min_length=1, max_length=200)
    answers: dict[str, Any] = Field(default_factory=dict)
    signature_type: Literal["typed", "drawn"] = "typed"
    signature_data: Optional[Any] = None
    emergency_contact: Optional[dict[str, Any]] = None
    photo_consent: bool = False


def _version(v) -> dict:
    return {"id": str(v.id), "version": v.version, "title": v.title, "body": v.body,
            "questions": v.questions or [], "published_at": v.published_at}


@router.get("")
def get_waiver(
    current_user: User = Depends(get_current_active_user),
    cfg: GymConfigValue = Depends(get_gym_config_for_active_user),
    db: Session = Depends(get_db),
):
    """The waiver to sign (text + questions) and whether this member has signed it."""
    tenant_id = str(current_user.tenant_id)
    status_ = onboarding_service.waiver_status(db, tenant_id, current_user.id, cfg)
    active = onboarding_service.active_waiver(db, tenant_id) if status_["enabled"] else None
    return {
        "success": True,
        "message": "Waiver fetched successfully",
        "data": {"status": status_, "waiver": _version(active) if active else None},
    }


@router.post("/sign")
def sign_waiver(
    body: SignWaiverRequest,
    request: Request,
    current_user: User = Depends(get_current_active_user),
    cfg: GymConfigValue = Depends(get_gym_config_for_active_user),
    db: Session = Depends(get_db),
):
    tenant_id = str(current_user.tenant_id)
    if not cfg.client_onboarding.waiver.enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="This gym has no waiver to sign")
    onboarding_service.sign_waiver(
        db,
        tenant_id=tenant_id,
        user_id=current_user.id,
        full_name=body.full_name,
        answers=body.answers,
        signature_type=body.signature_type,
        signature_data=body.signature_data,
        emergency_contact=body.emergency_contact,
        photo_consent=body.photo_consent,
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    return {
        "success": True,
        "message": "Waiver signed",
        "data": onboarding_service.client_onboarding(db, tenant_id, current_user.id, cfg),
    }


@router.get("/me")
def my_waiver(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """The member's own signed copy (their answers included)."""
    tenant_id = str(current_user.tenant_id)
    signature = onboarding_service.latest_signature(db, tenant_id, current_user.id)
    if signature is None:
        return {"success": True, "message": "Not signed yet", "data": None}
    from app.models.onboarding import WaiverVersion

    version = db.get(WaiverVersion, signature.waiver_version_id)
    return {
        "success": True,
        "message": "Signed waiver fetched successfully",
        "data": {
            "version": signature.version,
            "title": version.title if version else None,
            "body": version.body if version else None,
            "questions": (version.questions if version else []) or [],
            "full_name": signature.full_name,
            "signature_type": signature.signature_type,
            "signature_data": signature.signature_data,
            "answers": signature.answers,
            "emergency_contact": signature.emergency_contact,
            "photo_consent": signature.photo_consent,
            "signed_at": signature.signed_at,
        },
    }
