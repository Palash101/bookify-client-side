"""The gym's waiver for members: read it, sign it, see the signed copy.

Only when the gym enables it (gym_config.client_onboarding.waiver) and has published a
version (dashboard: Settings -> Waiver).
"""
import json
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.core.db.session import get_db
from app.core.rate_limit import client_ip
from app.dependencies import get_current_active_user, get_gym_config_for_active_user
from app.models.user import User
from app.schemas.gym_config_value import GymConfigValue
from app.services import onboarding_service

router = APIRouter()


# JSON size caps (bytes). A drawn signature is a few hundred points; anything far
# bigger is not a signature and would only bloat the table.
MAX_SIGNATURE_BYTES = 200_000
MAX_ANSWERS_BYTES = 20_000
MAX_CONTACT_BYTES = 2_000


def _json_size(value: Any) -> int:
    return len(json.dumps(value, default=str, separators=(",", ":")).encode("utf-8"))


class SignWaiverRequest(BaseModel):
    full_name: str = Field(..., min_length=1, max_length=200)
    answers: dict[str, Any] = Field(default_factory=dict)
    signature_type: Literal["typed", "drawn"] = "typed"
    signature_data: Optional[Any] = None
    emergency_contact: Optional[dict[str, Any]] = None
    photo_consent: bool = False

    @field_validator("signature_data")
    @classmethod
    def _signature_size(cls, value: Any) -> Any:
        if value is not None and _json_size(value) > MAX_SIGNATURE_BYTES:
            raise ValueError("Signature is too large")
        return value

    @field_validator("answers")
    @classmethod
    def _answers_size(cls, value: dict) -> dict:
        if _json_size(value) > MAX_ANSWERS_BYTES:
            raise ValueError("Answers are too long")
        return value

    @field_validator("emergency_contact")
    @classmethod
    def _contact_size(cls, value: Optional[dict]) -> Optional[dict]:
        if value is not None and _json_size(value) > MAX_CONTACT_BYTES:
            raise ValueError("Emergency contact is too long")
        return value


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
        # The member's IP (X-Forwarded-For behind Cloud Run), not the proxy's.
        ip_address=client_ip(request),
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
