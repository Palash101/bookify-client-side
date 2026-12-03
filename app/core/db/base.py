from app.core.db.session import Base

# Import all models here so Alembic can detect them
# Import in order to avoid circular dependency
from app.models.tenant import Tenant
from app.models.role import Role
from app.models.user import User
from app.models.otp import OTP
from app.models.tenant_api_key import TenantAPIKey
from app.models.class_schedule import ClassSchedule
from app.models.gym_class import GymClass
from app.models.client_trainer import ClientTrainer  # noqa: F401
from app.models.onboarding import ClientJoiningFee, WaiverSignature, WaiverVersion  # noqa: F401
from app.models.package_discount import PackageDiscount
from app.models.package import Package
from app.models.package_pricing import PackagePricing
from app.models.fitness_program import FitnessProgram
from app.models.tenant_payment_settings import TenantPaymentSettings
from app.models.sales import Sale
from app.models.sales_transactions import SalesTransactions
from app.models.wallet_transactions import WalletTransaction
from app.models.class_booking import ClassBooking
from app.models.user_package import UserPackage
from app.models.user_package_tracking import UserPackageTracking
from app.models.tenant_website_config import TenantWebsiteConfig
from app.models.tenant_website_sections import TenantWebsiteSection
from app.models.notification_template import NotificationTemplate
from app.models.event_event import EventEvent, EventStatus, EventType
from app.models.event_enroll import EventEnroll
from app.models.event_challenge import (
    EventBadge,
    EventCondition,
    EventReward,
    EventRewardGrant,
    EventRewardRel,
    UserBadge,
)

__all__ = [
    "Base",
    "Tenant",
    "User",
    "Role",
    "OTP",
    "TenantAPIKey",
    "ClassSchedule",
    "GymClass",
    "PackageDiscount",
    "Package",
    "PackagePricing",
    "FitnessProgram",
    "TenantPaymentSettings",
    "Sale",
    "SalesTransactions",
    "WalletTransaction",
    "ClassBooking",
    "UserPackage",
    "UserPackageTracking",
    "TenantWebsiteConfig",
    "TenantWebsiteSection",
    "NotificationTemplate",
    "EventEvent",
    "EventStatus",
    "EventType",
    "EventEnroll",
    "EventCondition",
    "EventReward",
    "EventRewardRel",
    "EventBadge",
    "EventRewardGrant",
    "UserBadge",
]
