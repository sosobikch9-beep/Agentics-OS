"""Request models for the AI LeadFlow automation builder API."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from ..models import StrictModel


class AutomationValidateRequest(StrictModel):
    input: dict[str, Any] = Field(default_factory=dict)
    config: dict[str, Any] = Field(default_factory=dict)


class AutomationRunCreate(StrictModel):
    input: dict[str, Any] = Field(default_factory=dict)
    config: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, max_length=200)
    initiated_by: str = Field(default="owner", max_length=60)


class AutomationExecuteRequest(StrictModel):
    approved: bool = False
