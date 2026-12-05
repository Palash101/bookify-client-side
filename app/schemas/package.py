from pydantic import BaseModel
from typing import Optional, Any, List
from datetime import date, datetime
from uuid import UUID
from decimal import Decimal

from app.schemas.transactions import PaginationMeta


class PackageDiscountResponse(BaseModel):
    id: UUID
    name: Optional[str] = None
    description: Optional[str] = None
    value: Optional[Decimal] = None
    validity_start: Optional[date] = None
    validity_end: Optional[date] = None
    type: Optional[str] = None
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class PackagePricingResponse(BaseModel):
    id: UUID
    package_id: UUID
    price: Optional[Decimal] = None
    discount_id: Optional[UUID] = None
    session_type: Optional[str] = None
    session_count: Optional[int] = None
    is_unlimited: Optional[bool] = None
    persons: Optional[int] = None
    discount: Optional[PackageDiscountResponse] = None

    class Config:
        from_attributes = True


class PackageResponse(BaseModel):
    id: UUID
    name: Optional[str] = None
    description: Optional[str] = None
    validity_start: Optional[date] = None
    validity_end: Optional[date] = None
    validity_days: Optional[int] = None
    sort_order: Optional[int] = None
    package_features: Optional[Any] = None
    terms_conditions: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    package_type: Optional[str] = None
    # normal | time_based | location | program_based | event_based — decides which
    # booking_restriction block applies (fitnez_main_backend/docs/booking-rules.md §1).
    feature_type: Optional[str] = None
    booking_restriction: Optional[Any] = None
    is_private: bool = False
    # Only for clients of this type, e.g. {"id": ..., "name": "Private"}; null = everyone.
    gym_user_type: Optional[dict[str, str]] = None
    pricing_list: List[PackagePricingResponse] = []
    already_purchased: Optional[bool] = None
    can_purchase: Optional[bool] = None

    class Config:
        from_attributes = True


class JoiningFeeDue(BaseModel):
    """Added to the signed-in member's next package purchase (gym joining fee)."""

    amount: float
    currency: str
    label: str


class AllPackagesListResponse(BaseModel):
    success: bool = True
    message: str = "Packages fetched successfully"
    data: List[PackageResponse]
    count: int
    pagination: Optional[PaginationMeta] = None
    # Set for a signed-in member who still owes the gym's joining fee; null otherwise.
    joining_fee_due: Optional[JoiningFeeDue] = None


class PackageDetailResponse(BaseModel):
    success: bool = True
    message: str = "Package detail fetched successfully"
    data: PackageResponse


class ActivePackageData(BaseModel):
    """
    Currently active package info for a user.
    Combines package + basic order metadata.
    """
    id: UUID  # sale / order id
    package_id: UUID
    package_name: Optional[str] = None
    package_description: Optional[str] = None
    # The package's client type, e.g. {"id": ..., "name": "Private"}; null = everyone.
    gym_user_type: Optional[dict[str, str]] = None
    feature_type: Optional[str] = None
    booking_restriction: Optional[Any] = None
    validity_days: Optional[int] = None
    validity_end: Optional[date] = None

    status: str
    purchased_at: datetime
    expires_at: Optional[datetime] = None

    # Sale / payment — what user actually paid (no full pricing/discount tree)
    sale_type: Optional[str] = None  # package_gateway | package_wallet
    amount: Optional[Decimal] = None
    currency: Optional[str] = None

    # Sessions / classes quota for this purchase (from pricing + sale metadata + usage)
    session_type: Optional[str] = None  # e.g. sessions, class
    is_unlimited: bool = False
    session_count: Optional[int] = None  # total included; null if unlimited or unknown
    sessions_remaining: Optional[int] = None  # user_packages.session_count; null if unlimited
    sessions_used: int = 0  # total_session minus remaining balance


class ActivePackagesListResponse(BaseModel):
    success: bool = True
    message: str = "Active packages fetched successfully"
    data: List[ActivePackageData]
    count: int
    pagination: Optional[PaginationMeta] = None
