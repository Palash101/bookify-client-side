# Models package
# Import in order to avoid circular dependencies
from app.models.tenant import Tenant
from app.models.role import Role
from app.models.user import User
from app.models.otp import OTP
from app.models.tenant_api_key import TenantAPIKey
from app.models.class_schedule import ClassSchedule
from app.models.gym_class import GymClass
from app.models.client_trainer import ClientTrainer
from app.models.onboarding import ClientJoiningFee, WaiverSignature, WaiverVersion
from app.models.package_discount import PackageDiscount
from app.models.package import Package
from app.models.package_pricing import PackagePricing
from app.models.location import Location
from app.models.wallet_transactions import WalletTransaction
from app.models.tenant_setting import TenantSetting
from app.models.class_booking import ClassBooking
from app.models.user_package import UserPackage
from app.models.user_package_tracking import (
    SessionTxnSource,
    SessionTxnType,
    UserPackageTracking,
)
from app.models.tenant_website_config import TenantWebsiteConfig
from app.models.tenant_website_sections import TenantWebsiteSection
from app.models.notification_template import NotificationTemplate, NotificationTemplateType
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
    "Tenant",
    "Role",
    "User",
    "OTP",
    "TenantAPIKey",
    "ClassSchedule",
    "GymClass",
    "ClientTrainer",
    "PackageDiscount",
    "Package",
    "PackagePricing",
    "Location",
    "WalletTransaction",
    "TenantSetting",
    "ClassBooking",
    "UserPackage",
    "UserPackageTracking",
    "SessionTxnType",
    "SessionTxnSource",
    "TenantWebsiteConfig",
    "TenantWebsiteSection",
    "NotificationTemplate",
    "NotificationTemplateType",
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
