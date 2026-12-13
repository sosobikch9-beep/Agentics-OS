"""Request models for the Phase 6 AI customer response system."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from ..models import StrictModel

CHANNELS = ("email", "phone", "sms", "website", "form", "social", "other")


class InquiryCreate(StrictModel):
    lead_id: str | None = Field(default=None, max_length=64)
    customer_name: str = Field(default="", max_length=160)
    customer_email: str = Field(default="", max_length=320)
    customer_phone: str = Field(default="", max_length=80)
    channel: str = Field(default="email", max_length=40)
    subject: str = Field(default="", max_length=200)
    message: str = Field(min_length=2, max_length=8000)
    metadata: dict[str, Any] = Field(default_factory=dict)


class InquiryDraftRequest(StrictModel):
    use_ai: bool = True
    tone: str = Field(default="professional", max_length=40)
    max_knowledge_items: int = Field(default=5, ge=1, le=10)


class InquiryDraftDecision(StrictModel):
    decision: str = Field(pattern="^(approved|rejected)$")
    note: str = Field(default="", max_length=1000)
    decided_by: str = Field(default="owner", max_length=120)
