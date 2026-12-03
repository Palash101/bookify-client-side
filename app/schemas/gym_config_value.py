from typing import Any, Optional
import json

from pydantic import BaseModel, ConfigDict, Field, AliasChoices


ORG_CONFIG_KEYS = (
    "organization_config",
    "organizationConfig",
    "organisation_config",
    "organisationConfig",
    # DB typo seen in shared-001 gym_config rows
    "orgnization_config",
    "orgnizationConfig",
)

TIMEZONE_KEYS = (
    "timezone",
    "timeZone",
    "time_zone",
    "Timezone",
    "timeone",  # common typo in stored JSON
    "Timeone",
)


def _parse_json_mapping(raw: Any) -> Optional[dict]:
    if raw is None:
        return None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError, json.JSONDecodeError):
            return None
    if not isinstance(raw, dict):
        return None
    return raw


def _extract_organization_config(raw: dict) -> dict:
    for key in ORG_CONFIG_KEYS:
        org = raw.get(key)
        if org is None:
            continue
        parsed = _parse_json_mapping(org)
        if parsed is not None:
            return parsed
    return {}


def _extract_timezone(org: dict) -> Optional[str]:
    for key in TIMEZONE_KEYS:
        value = org.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


def normalize_gym_config_payload(raw: Any) -> Optional[dict]:
    """
    Normalize settings.gym_config.value into the shape expected by GymConfigValue.
    Handles camelCase keys, nested value/data wrappers, and JSON strings.
    """
    data = _parse_json_mapping(raw)
    if data is None:
        return None

    for wrapper_key in ("value", "data", "config"):
        wrapped = data.get(wrapper_key)
        if wrapped is not None:
            parsed = _parse_json_mapping(wrapped)
            if parsed is not None:
                data = parsed
                break

    org = _extract_organization_config(data)
    if org:
        normalized_org = dict(org)
        tz = _extract_timezone(org)
        if tz:
            normalized_org["timezone"] = tz
        currency = org.get("currency") or org.get("Currency")
        if currency is not None and str(currency).strip():
            normalized_org["currency"] = str(currency).strip()
        data = {**data, "organization_config": normalized_org}

    return data


class OrganizationConfig(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    currency: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("currency", "Currency"),
    )
    timezone: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices(*TIMEZONE_KEYS),
    )


# Defaults for keys a gym's config doesn't have. They match what a new gym starts with
# (admin backend tenant_settings.py) and what the staff backend falls back to, so a
# missing key never makes the member app stricter than the dashboard.


class PaymentPricingConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    enable_free_classes: bool = True
    enable_class_package: bool = True
    enable_pay_per_class: bool = True


class BookingSettingsConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    allow_waiting_list: bool = True
    auto_confirm_booking: bool = True
    allow_late_cancellations: bool = True
    cancellation_window_hours: int = 24
    advance_booking_window_days: int = 30
    booking_cutoff_minutes: int = 0
    # open | assigned_only | mixed (see services/trainer_assignment_service.py)
    trainer_assignment_mode: str = "open"


class AttendanceCheckInConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    no_show_penalty: Optional[str] = None
    auto_mark_no_shows: bool = False
    enable_qr_code_check_in: bool = False
    late_arrival_grace_period: bool = False
    # no_show_penalty = "booking_block": blocked for booking_block_days once the member
    # has no_show_limit no-shows within no_show_period_days.
    no_show_limit: int = 3
    no_show_period_days: int = 30
    booking_block_days: int = 7


class ClassConfigurationConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    spot_reservation: bool = False
    default_class_capacity: Optional[int] = None
    default_class_duration: Optional[int] = None
    multiple_floor_layouts: bool = False
    enable_male_only_classes: bool = False
    enable_female_only_classes: bool = False


class NotificationSettingsConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    class_reminder: bool = True
    waitlist_updates: bool = True
    booking_confirmation: bool = True
    birthday_notification: bool = True


class JoiningFeeConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    enabled: bool = False
    amount: float = 0
    label: str = "Joining fee"
    # Stamped by the main backend when the fee is turned on (ISO time): clients with a
    # package from before don't owe it.
    applies_from: Optional[str] = None


class WaiverConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    enabled: bool = False
    # booking | purchase | both: what a client can't do until they sign
    required_before: str = "booking"


class ClientOnboardingConfig(BaseModel):
    """Optional per gym (gym_config.client_onboarding); off by default."""

    model_config = ConfigDict(extra="ignore")

    joining_fee: JoiningFeeConfig = Field(default_factory=JoiningFeeConfig)
    waiver: WaiverConfig = Field(default_factory=WaiverConfig)


class GymConfigValue(BaseModel):
    """
    Parsed gym_config JSON from public.settings.value.

    - Each known subsection ignores unknown keys inside it (safe partial / evolving JSON).
    - Root uses extra='allow' so new top-level sections survive parse + model_dump()
      (booking code can ignore them until supported).
    """

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    organization_config: OrganizationConfig = Field(
        default_factory=OrganizationConfig,
        validation_alias=AliasChoices(*ORG_CONFIG_KEYS),
    )
    payment_pricing: PaymentPricingConfig = Field(default_factory=PaymentPricingConfig)
    booking_settings: BookingSettingsConfig = Field(default_factory=BookingSettingsConfig)
    attendance_check_in: AttendanceCheckInConfig = Field(default_factory=AttendanceCheckInConfig)
    class_configuration: ClassConfigurationConfig = Field(default_factory=ClassConfigurationConfig)
    notification_settings: NotificationSettingsConfig = Field(
        default_factory=NotificationSettingsConfig
    )
    client_onboarding: ClientOnboardingConfig = Field(default_factory=ClientOnboardingConfig)

    def resolved_currency(self, default: str = "QAR") -> str:
        raw = (self.organization_config.currency or "").strip()
        return raw.upper() if raw else default

    def resolved_timezone_name(self, default: str = "UTC") -> str:
        """Timezone from settings.gym_config.organization_config.timezone only."""
        raw = (self.organization_config.timezone or "").strip()
        return raw if raw else default

    @classmethod
    def from_json(cls, raw: Any) -> "GymConfigValue":
        normalized = normalize_gym_config_payload(raw)
        if not normalized:
            return cls()
        return cls.model_validate(normalized)
