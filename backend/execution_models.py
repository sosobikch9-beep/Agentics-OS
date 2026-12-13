"""Request models for the autonomous execution layer."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from .models import StrictModel

AutonomyLevel = Literal["read_only", "draft_recommend", "execute_reversible", "execute_approved_workflows"]


class AutonomyPolicyUpdate(StrictModel):
    level: AutonomyLevel | None = None
    allow_read_tools: bool | None = None
    allow_draft_tools: bool | None = None
    allow_reversible_tools: bool | None = None
    allow_external_tools: bool | None = None
    require_approval_external_send: bool | None = None
    require_approval_deploy: bool | None = None
    require_approval_financial: bool | None = None
    require_approval_contract: bool | None = None
    require_approval_destructive: bool | None = None
    require_approval_account_change: bool | None = None
    max_auto_retries: int | None = Field(default=None, ge=0, le=5)
    model_routing: dict[str, Any] | None = None


class ToolExecuteRequest(StrictModel):
    tool_name: str = Field(min_length=1, max_length=120)
    arguments: dict[str, Any] = Field(default_factory=dict)
    approved: bool = False


class WorkflowRunRequest(StrictModel):
    workflow_type: Literal["objective_delegation", "tool_call"] = "objective_delegation"
    name: str | None = Field(default=None, max_length=200)
    objective_id: str | None = None
    tool_name: str | None = None
    arguments: dict[str, Any] = Field(default_factory=dict)
    run_project_now: bool = True
    use_ai: bool = True
    approved: bool = False


class IntegrationUpsert(StrictModel):
    tool_name: str = Field(min_length=1, max_length=120)
    provider: str = Field(default="", max_length=120)
    status: Literal["configured", "active", "disabled"] = "configured"
    config: dict[str, Any] = Field(default_factory=dict)
    secret_ref: str | None = Field(default=None, max_length=300)


ServiceOrderStatus = Literal[
    "requested", "planned", "in_progress", "qa", "awaiting_approval", "delivered",
    "blocked", "failed", "cancelled", "revision_required",
    # legacy aliases accepted for compatibility
    "received", "planning",
]


class ServiceOrderCreate(StrictModel):
    customer_name: str = Field(min_length=1, max_length=200)
    customer_contact: str = Field(default="", max_length=300)
    title: str = Field(min_length=1, max_length=200)
    service_type: str = Field(default="general", max_length=120)
    requirements: str = Field(default="", max_length=10000)
    priority: Literal["low", "medium", "high", "urgent"] = "medium"
    deadline_at: str | None = Field(default=None, max_length=40)
    requested_by: str = Field(default="", max_length=200)


class ServiceOrderUpdate(StrictModel):
    status: ServiceOrderStatus | None = None
    assigned_project_id: str | None = None
    workflow_run_id: str | None = None
    blocked_reason: str | None = Field(default=None, max_length=2000)
    revision_note: str | None = Field(default=None, max_length=2000)
    note: str | None = Field(default=None, max_length=2000)
    actor: str = Field(default="owner", max_length=120)


class DeliveryTaskCreate(StrictModel):
    title: str = Field(min_length=3, max_length=200)
    description: str = Field(default="", max_length=5000)
    agent_id: str | None = Field(default=None, pattern=r"^[a-z0-9_-]+$", max_length=60)
    priority: Literal["low", "medium", "high", "urgent"] = "medium"
    assigned_type: Literal["agent", "workflow", "manual"] = "agent"
    assigned_ref: str | None = Field(default=None, max_length=200)
    depends_on: list[str] = Field(default_factory=list)
    duplicate_key: str | None = Field(default=None, max_length=200)
    approval_required: bool = False


class DeliveryTaskUpdate(StrictModel):
    status: Literal["pending", "running", "waiting_approval", "completed", "failed", "cancelled", "blocked"] | None = None
    agent_id: str | None = Field(default=None, pattern=r"^[a-z0-9_-]+$", max_length=60)
    output: str | None = Field(default=None, max_length=20000)
    error: str | None = Field(default=None, max_length=2000)
    blocked_reason: str | None = Field(default=None, max_length=2000)
    execution_evidence: dict[str, Any] | None = None
    note: str | None = Field(default=None, max_length=2000)


class QACheckCreate(StrictModel):
    name: str = Field(min_length=2, max_length=200)
    description: str = Field(default="", max_length=2000)
    check_type: Literal["manual", "artifact_exists", "workflow_completed", "no_critical_errors", "approval_present", "evidence_present"] = "manual"
    required: bool = True
    config: dict[str, Any] = Field(default_factory=dict)


class QARunRequest(StrictModel):
    notes: str = Field(default="", max_length=2000)
    checked_by: str = Field(default="owner", max_length=120)


class EvidenceCreate(StrictModel):
    task_id: str | None = Field(default=None, max_length=64)
    evidence_type: str = Field(min_length=2, max_length=80)
    title: str = Field(default="", max_length=200)
    reference: str = Field(default="", max_length=2000)
    artifact_path: str | None = Field(default=None, max_length=500)
    verification_status: Literal["recorded", "verified", "rejected"] = "recorded"
    qa_result: Literal["not_checked", "pass", "fail"] = "not_checked"
    source: str = Field(default="manual", max_length=80)
    metadata: dict[str, Any] = Field(default_factory=dict)


class EvidenceVerifyRequest(StrictModel):
    status: Literal["recorded", "verified", "rejected"] = "verified"
    note: str = Field(default="", max_length=2000)


class QAResultRequest(StrictModel):
    check_name: str = Field(min_length=2, max_length=200)
    status: Literal["pass", "fail", "waived"]
    notes: str = Field(default="", max_length=2000)
    checked_by: str = Field(default="owner", max_length=120)
    evidence_ids: list[str] = Field(default_factory=list)


class DeliveryApprovalDecision(StrictModel):
    decision: Literal["approved", "rejected", "revision_requested"]
    note: str = Field(default="", max_length=2000)
    decided_by: str = Field(default="customer", max_length=120)


class SupportTicketCreate(StrictModel):
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=10000)
    requester: str = Field(default="", max_length=200)
    priority: Literal["low", "medium", "high", "urgent"] = "medium"
    category: str = Field(default="general", max_length=80)


class SupportTicketUpdate(StrictModel):
    status: Literal["open", "triaged", "in_progress", "waiting_customer", "resolved", "escalated", "closed"] | None = None
    priority: Literal["low", "medium", "high", "urgent"] | None = None
    assigned_agent_id: str | None = None
    resolution: str | None = Field(default=None, max_length=10000)
