"""Validated request models for the lead-generation API.

All models inherit :class:`backend.models.StrictModel`, so unexpected fields are
rejected. Contact details are always optional: a lead can be researched and
qualified before any contact information exists.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from ..models import (
    CampaignStatus,
    LeadStage,
    StrictModel,
    VerificationStatus,
)

LeadStatus = Literal[
    "new",
    "contacted",
    "replied",
    "interested",
    "not_interested",
    "converted",
    "archived",
]
LeadSourceType = Literal["manual", "csv", "discovery", "api", "website_form"]
DiscoveryProviderName = Literal[
    "manual",
    "duckduckgo",
    "duckduckgo_html",
    "google",
    "google_places",
    "search_api",
    "directory_api",
    "website_url",
]
EnrichmentProviderName = Literal["none", "noop", "website", "clearbit"]
OutreachTone = Literal["professional", "friendly", "direct"]
CampaignLeadStage = Literal[
    "targeted",
    "researching",
    "contact_ready",
    "contacted",
    "responded",
    "interested",
    "converted",
    "not_interested",
]


class LeadCreate(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    legal_name: str | None = Field(default=None, max_length=200)
    domain: str | None = Field(default=None, max_length=253)
    website: str | None = Field(default=None, max_length=500)
    industry: str | None = Field(default=None, max_length=120)
    country: str | None = Field(default=None, max_length=120)
    region: str | None = Field(default=None, max_length=120)
    city: str | None = Field(default=None, max_length=120)
    description: str = Field(default="", max_length=5000)
    source_type: LeadSourceType = "manual"
    source_url: str | None = Field(default=None, max_length=1000)
    verification_status: VerificationStatus = "unverified"
    contact_email: str | None = Field(default=None, max_length=320)
    contact_phone: str | None = Field(default=None, max_length=80)
    contact_name: str | None = Field(default=None, max_length=160)
    contact_role: str | None = Field(default=None, max_length=160)
    notes: str = Field(default="", max_length=5000)


class LeadUpdate(StrictModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    legal_name: str | None = Field(default=None, max_length=200)
    domain: str | None = Field(default=None, max_length=253)
    website: str | None = Field(default=None, max_length=500)
    industry: str | None = Field(default=None, max_length=120)
    country: str | None = Field(default=None, max_length=120)
    region: str | None = Field(default=None, max_length=120)
    city: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=5000)
    source_url: str | None = Field(default=None, max_length=1000)
    verification_status: VerificationStatus | None = None
    contact_email: str | None = Field(default=None, max_length=320)
    contact_phone: str | None = Field(default=None, max_length=80)
    contact_name: str | None = Field(default=None, max_length=160)
    contact_role: str | None = Field(default=None, max_length=160)
    status: LeadStatus | None = None
    stage: LeadStage | None = None
    owner_agent_id: str | None = Field(default=None, max_length=60)
    notes: str | None = Field(default=None, max_length=5000)


class CsvImportRequest(StrictModel):
    csv_text: str = Field(min_length=1, max_length=2_000_000)
    source_name: str = Field(default="csv-import", min_length=1, max_length=120)


class DiscoveryRequest(StrictModel):
    provider: DiscoveryProviderName = "manual"
    query: str = Field(min_length=2, max_length=300)
    limit: int = Field(default=10, ge=1, le=50)


class EnrichRequest(StrictModel):
    provider: EnrichmentProviderName = "none"


class QualificationCriteria(StrictModel):
    industries: list[str] = Field(default_factory=list, max_length=50)
    countries: list[str] = Field(default_factory=list, max_length=50)
    regions: list[str] = Field(default_factory=list, max_length=50)
    keywords: list[str] = Field(default_factory=list, max_length=50)
    # Services the seller offers (used for transparent service compatibility)
    # and explicit need signals (used for potential business need).
    services: list[str] = Field(default_factory=list, max_length=50)
    needs: list[str] = Field(default_factory=list, max_length=50)
    min_score: int | None = Field(default=None, ge=0, le=100)


class QualifyRequest(StrictModel):
    criteria: QualificationCriteria = Field(default_factory=QualificationCriteria)
    use_ai: bool = True


class CampaignCreate(StrictModel):
    name: str = Field(min_length=2, max_length=200)
    goal: str = Field(default="", max_length=5000)
    status: CampaignStatus = "draft"
    icp: dict[str, Any] = Field(default_factory=dict)
    budget: dict[str, Any] = Field(default_factory=dict)
    start_date: str | None = Field(default=None, max_length=40)
    end_date: str | None = Field(default=None, max_length=40)


class CampaignUpdate(StrictModel):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    goal: str | None = Field(default=None, max_length=5000)
    status: CampaignStatus | None = None
    icp: dict[str, Any] | None = None
    budget: dict[str, Any] | None = None
    start_date: str | None = Field(default=None, max_length=40)
    end_date: str | None = Field(default=None, max_length=40)


class CampaignLeadRequest(StrictModel):
    lead_id: str = Field(min_length=1, max_length=64)
    stage: CampaignLeadStage = "targeted"


class OutreachRequest(StrictModel):
    lead_id: str = Field(min_length=1, max_length=64)
    campaign_id: str | None = Field(default=None, max_length=64)
    tone: OutreachTone = "professional"
    use_ai: bool = True


class OutreachDecision(StrictModel):
    decision: Literal["approved", "rejected"]
    note: str = Field(default="", max_length=1000)
    decided_by: str = Field(default="human", min_length=1, max_length=80)
