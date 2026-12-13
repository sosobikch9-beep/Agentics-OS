"""Pydantic request models and the CEO plan schema."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Priority = Literal["low", "medium", "high"]
TaskStatus = Literal["pending", "running", "waiting_approval", "completed", "failed", "cancelled"]

LeadStage = Literal[
    "discovered",
    "researching",
    "qualified",
    "unqualified",
    "contact_ready",
    "outreach_drafted",
    "awaiting_approval",
    "contacted",
    "responded",
    "interested",
    "not_interested",
    "converted",
    "archived",
]
VerificationStatus = Literal[
    "unverified",
    "partially_verified",
    "verified_public_source",
    "simulated",
]
CampaignStatus = Literal[
    "draft",
    "validated",
    "running",
    "completed",
    "failed",
    "cancelled",
]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ObjectiveCreate(StrictModel):
    title: str = Field(min_length=3, max_length=200)
    description: str = Field(default="", max_length=5000)


class PlanRequest(StrictModel):
    use_ai: bool = True


class ReportRequest(StrictModel):
    use_ai: bool = True


class TaskCreate(StrictModel):
    title: str = Field(min_length=3, max_length=200)
    description: str = Field(default="", max_length=5000)
    agent_id: str = Field(pattern=r"^[a-z0-9_-]+$", max_length=60)
    objective_id: str | None = Field(default=None, max_length=40)
    priority: Priority = "medium"
    approval_required: bool = False
    approval_reason: str | None = Field(default=None, max_length=500)


class TaskUpdate(StrictModel):
    title: str | None = Field(default=None, min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    agent_id: str | None = Field(default=None, pattern=r"^[a-z0-9_-]+$", max_length=60)
    priority: Priority | None = None
    approval_required: bool | None = None
    approval_reason: str | None = Field(default=None, max_length=500)


class ApprovalDecision(StrictModel):
    decision: Literal["approved", "rejected"]
    note: str = Field(default="", max_length=1000)


class MemoryCreate(StrictModel):
    title: str = Field(min_length=3, max_length=160)
    content: str = Field(min_length=1, max_length=20000)
    category: str = Field(default="general", min_length=2, max_length=40)
    source: str | None = Field(default=None, max_length=300)
    agent_id: str | None = Field(default=None, pattern=r"^[a-z0-9_-]+$", max_length=60)


class SettingsUpdate(StrictModel):
    company_name: str | None = Field(default=None, min_length=1, max_length=80)
    llm_provider: Literal["ollama", "mock", "disabled"] | None = None
    ollama_url: str | None = Field(default=None, min_length=8, max_length=300)
    model: str | None = Field(default=None, min_length=1, max_length=120)
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=64, le=8192)
    request_timeout: int | None = Field(default=None, ge=5, le=600)
    planner_max_tasks: int | None = Field(default=None, ge=1, le=8)
    lead_score_threshold: int | None = Field(default=None, ge=0, le=100)
    lead_web_research: bool | None = None


class PlanTask(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    title: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=10, max_length=2000)
    agent_id: str = Field(min_length=2, max_length=60)
    priority: Priority = "medium"
    approval_required: bool = False


class Plan(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    summary: str = Field(default="", max_length=2000)
    tasks: list[PlanTask] = Field(min_length=1, max_length=8)
