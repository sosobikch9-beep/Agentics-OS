"""Validated request models for AI LeadFlow onboarding.

Sensitive values such as passwords and API keys are never part of these models.
Strict models reject unknown fields so a client cannot smuggle credentials into
stored JSON.
"""

from __future__ import annotations

from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import Field, field_validator

from ..models import StrictModel

CHANNEL_KINDS = Literal[
    "website",
    "email",
    "phone",
    "sms",
    "form",
    "linkedin",
    "facebook",
    "instagram",
    "x",
    "other",
]
KNOWLEDGE_KINDS = Literal[
    "service_description",
    "approved_price",
    "business_policy",
    "faq",
    "availability",
    "response_guideline",
]
ONBOARDING_STATUSES = Literal["draft", "in_progress", "complete"]
KNOWLEDGE_KIND_VALUES = (
    "service_description",
    "approved_price",
    "business_policy",
    "faq",
    "availability",
    "response_guideline",
)
SENSITIVE_TERMS = (
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "auth_header",
    "credential",
    "private_key",
)


def _reject_secrets(value: Any, path: str = "") -> Any:
    """Recursively reject keys that look like credentials."""

    if isinstance(value, dict):
        for key, item in value.items():
            lowered = str(key).lower()
            if any(term in lowered for term in SENSITIVE_TERMS):
                where = f"{path}.{key}" if path else str(key)
                raise ValueError(
                    f"Sensitive field '{where}' is not allowed; use a secret manager "
                    "or environment variable."
                )
            _reject_secrets(item, f"{path}.{key}" if path else str(key))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _reject_secrets(item, f"{path}[{index}]")
    return value


def _clean_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, (list, tuple, set)):
        items = list(value)
    else:
        items = []
    output: list[str] = []
    for item in items:
        text = str(item).strip()
        if text and text not in output:
            output.append(text)
    return output


class StringList(StrictModel):
    values: list[str] = Field(default_factory=list, max_length=50)

    @field_validator("values", mode="before")
    @classmethod
    def _coerce(cls, value: Any) -> list[str]:
        return _clean_list(value)


class PublicContactChannel(StrictModel):
    kind: CHANNEL_KINDS = "other"
    value: str = Field(min_length=1, max_length=320)
    label: str = Field(default="", max_length=120)
    note: str = Field(default="", max_length=300)


class OperatingHours(StrictModel):
    timezone: str = Field(default="UTC", max_length=64)
    monday: str = Field(default="", max_length=120)
    tuesday: str = Field(default="", max_length=120)
    wednesday: str = Field(default="", max_length=120)
    thursday: str = Field(default="", max_length=120)
    friday: str = Field(default="", max_length=120)
    saturday: str = Field(default="", max_length=120)
    sunday: str = Field(default="", max_length=120)
    notes: str = Field(default="", max_length=500)


class BusinessProfileUpdate(StrictModel):
    business_name: str | None = Field(default=None, min_length=2, max_length=200)
    website: str | None = Field(default=None, max_length=500)
    industry: str | None = Field(default=None, max_length=120)
    country: str | None = Field(default=None, max_length=120)
    service_regions: list[str] | None = Field(default=None, max_length=50)
    business_description: str | None = Field(default=None, max_length=5000)
    services_offered: list[str] | None = Field(default=None, max_length=50)
    operating_hours: OperatingHours | None = None
    public_contact_channels: list[PublicContactChannel] | None = Field(
        default=None, max_length=30
    )

    @field_validator("service_regions", "services_offered", mode="before")
    @classmethod
    def _coerce_lists(cls, value: Any) -> Any:
        return _clean_list(value) if value is not None else None

    @field_validator("website")
    @classmethod
    def _valid_website(cls, value: str | None) -> str | None:
        if value in (None, ""):
            return value
        parsed = urlparse(value)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("Website must be a valid http(s) URL.")
        return value


class CommunicationConfigUpdate(StrictModel):
    """Non-secret communication configuration.

    CRM fields describe an existing system by name/type only. Credentials,
    passwords, tokens and API keys must be supplied outside this system.
    """

    enabled_channels: list[CHANNEL_KINDS] = Field(default_factory=list, max_length=10)
    preferred_channel: CHANNEL_KINDS | None = None
    preferred_language: str = Field(default="en", min_length=2, max_length=20)
    response_style: str = Field(default="professional", max_length=100)
    communication_preferences: dict[str, Any] = Field(default_factory=dict)
    crm_information: dict[str, Any] = Field(default_factory=dict)
    follow_up_rules: list[str] = Field(default_factory=list, max_length=30)

    @field_validator("communication_preferences", "crm_information")
    @classmethod
    def _no_secrets(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _reject_secrets(value)

    @field_validator("follow_up_rules", mode="before")
    @classmethod
    def _coerce_rules(cls, value: Any) -> list[str]:
        return _clean_list(value)


class KnowledgeItemCreate(StrictModel):
    kind: KNOWLEDGE_KINDS = "faq"
    title: str = Field(min_length=2, max_length=200)
    content: str = Field(min_length=1, max_length=10000)
    metadata: dict[str, Any] = Field(default_factory=dict)
    approved: bool = True

    @field_validator("metadata")
    @classmethod
    def _no_secrets(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _reject_secrets(value)


class KnowledgeItemUpdate(StrictModel):
    kind: KNOWLEDGE_KINDS | None = None
    title: str | None = Field(default=None, min_length=2, max_length=200)
    content: str | None = Field(default=None, min_length=1, max_length=10000)
    metadata: dict[str, Any] | None = None
    approved: bool | None = None

    @field_validator("metadata")
    @classmethod
    def _no_secrets(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        if value is None:
            return None
        return _reject_secrets(value)


class LeadQualificationConfigUpdate(StrictModel):
    target_industries: list[str] = Field(default_factory=list, max_length=50)
    service_areas: list[str] = Field(default_factory=list, max_length=50)
    desired_customer_types: list[str] = Field(default_factory=list, max_length=50)
    qualification_criteria: list[str] = Field(default_factory=list, max_length=50)
    disqualification_criteria: list[str] = Field(default_factory=list, max_length=50)
    min_score: int | None = Field(default=None, ge=0, le=100)

    @field_validator(
        "target_industries",
        "service_areas",
        "desired_customer_types",
        "qualification_criteria",
        "disqualification_criteria",
        mode="before",
    )
    @classmethod
    def _coerce_lists(cls, value: Any) -> list[str]:
        return _clean_list(value)


class FollowUpPolicyUpdate(StrictModel):
    """Follow-up configuration. External sending stays disabled by default."""

    follow_ups_enabled: bool = False
    external_sending_enabled: bool = False
    permitted_intervals_hours: list[int] = Field(default_factory=list, max_length=20)
    max_attempts: int = Field(default=0, ge=0, le=20)
    consent_requirement: str = Field(default="explicit", max_length=200)
    stop_conditions: list[str] = Field(default_factory=list, max_length=30)
    channel: CHANNEL_KINDS = "email"

    @field_validator("permitted_intervals_hours", mode="before")
    @classmethod
    def _coerce_intervals(cls, value: Any) -> list[int]:
        if value is None:
            return []
        items = value if isinstance(value, (list, tuple, set)) else [value]
        result: list[int] = []
        for item in items:
            number = int(item)
            if number <= 0:
                raise ValueError("Follow-up intervals must be positive hours.")
            if number not in result:
                result.append(number)
        if len(result) > 20:
            raise ValueError("At most 20 follow-up intervals are allowed.")
        return result

    @field_validator("stop_conditions", mode="before")
    @classmethod
    def _coerce_stop_conditions(cls, value: Any) -> list[str]:
        return _clean_list(value)


class AutonomyConfigUpdate(StrictModel):
    """Explicit, low-risk automation permissions.

    Auto-replies are always off until every authorization condition is met.
    """

    automation_level: Literal["none", "draft_only", "assisted", "authorized_auto_reply"] = "none"
    auto_replies_enabled: bool = False
    explicit_authorization: bool = False
    authorization_note: str = Field(default="", max_length=1000)
    permitted_auto_reply_channels: list[CHANNEL_KINDS] = Field(
        default_factory=list, max_length=10
    )
    low_risk_only: bool = True
    require_approved_knowledge_only: bool = True
    human_review_required: bool = True


class OnboardingUpdate(StrictModel):
    """Partial update; omitted sections remain unchanged."""

    business: BusinessProfileUpdate | None = None
    communication: CommunicationConfigUpdate | None = None
    qualification: LeadQualificationConfigUpdate | None = None
    follow_up: FollowUpPolicyUpdate | None = None
    autonomy: AutonomyConfigUpdate | None = None
    status: ONBOARDING_STATUSES | None = None
