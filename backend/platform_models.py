"""Request models for the platform transformation endpoints.

All models are additive and reuse ``StrictModel`` (unknown fields are rejected)
so a client cannot smuggle in unexpected configuration.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from .models import StrictModel

ProviderKind = Literal["ollama", "openai_compatible", "mock"]


class ProviderCreate(StrictModel):
    name: str = Field(min_length=2, max_length=120)
    kind: ProviderKind
    base_url: str = Field(default="", max_length=500)
    credential_env: str = Field(default="", max_length=120)
    models: list[str] = Field(default_factory=list)
    timeout_seconds: int = Field(default=60, ge=1, le=600)
    concurrency_limit: int = Field(default=4, ge=1, le=200)
    rate_limit_per_minute: int = Field(default=60, ge=0, le=100000)
    cost_per_1k_input_cents: float = Field(default=0, ge=0, le=100000)
    cost_per_1k_output_cents: float = Field(default=0, ge=0, le=100000)
    enabled: bool = True


class ProviderUpdate(StrictModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    base_url: str | None = Field(default=None, max_length=500)
    credential_env: str | None = Field(default=None, max_length=120)
    models: list[str] | None = None
    timeout_seconds: int | None = Field(default=None, ge=1, le=600)
    concurrency_limit: int | None = Field(default=None, ge=1, le=200)
    rate_limit_per_minute: int | None = Field(default=None, ge=0, le=100000)
    cost_per_1k_input_cents: float | None = Field(default=None, ge=0, le=100000)
    cost_per_1k_output_cents: float | None = Field(default=None, ge=0, le=100000)
    enabled: bool | None = None


class ServerCreate(StrictModel):
    provider_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=2, max_length=120)
    endpoint: str = Field(default="", max_length=500)
    models: list[str] = Field(default_factory=list)
    capabilities: list[str] = Field(default_factory=list)
    priority: int = Field(default=100, ge=0, le=10000)
    weight: int = Field(default=1, ge=1, le=100)
    max_concurrency: int = Field(default=4, ge=1, le=500)
    max_queue_depth: int = Field(default=100, ge=0, le=100000)


class ServerUpdate(StrictModel):
    provider_id: str | None = Field(default=None, max_length=64)
    name: str | None = Field(default=None, min_length=2, max_length=120)
    endpoint: str | None = Field(default=None, max_length=500)
    models: list[str] | None = None
    capabilities: list[str] | None = None
    priority: int | None = Field(default=None, ge=0, le=10000)
    weight: int | None = Field(default=None, ge=1, le=100)
    max_concurrency: int | None = Field(default=None, ge=1, le=500)
    max_queue_depth: int | None = Field(default=None, ge=0, le=100000)
    status: Literal["unknown", "online", "degraded", "offline"] | None = None


class AiRouteRequest(StrictModel):
    task_type: str = Field(default="general", max_length=80)
    capabilities: list[str] = Field(default_factory=list)
    model: str = Field(default="", max_length=200)
    strategy: Literal["capacity_aware", "least_loaded", "round_robin", "health_aware", "priority"] = "capacity_aware"
    cost_limit_cents: float | None = Field(default=None, ge=0)
    reserve: bool = False


class AiChatRequest(StrictModel):
    messages: list[dict[str, str]] = Field(min_length=1, max_length=50)
    task_type: str = Field(default="general", max_length=80)
    capabilities: list[str] = Field(default_factory=list)
    model: str = Field(default="", max_length=200)
    strategy: Literal["capacity_aware", "least_loaded", "round_robin", "health_aware", "priority"] = "capacity_aware"
    json_mode: bool = False
    max_tokens: int = Field(default=1024, ge=1, le=32000)
    cost_limit_cents: float | None = Field(default=None, ge=0)
    idempotency_key: str | None = Field(default=None, max_length=200)


class JobCreate(StrictModel):
    job_type: str = Field(min_length=1, max_length=80)
    payload: dict[str, Any] = Field(default_factory=dict)
    queue: str = Field(default="default", max_length=60)
    priority: int = Field(default=5, ge=0, le=100)
    max_attempts: int = Field(default=3, ge=1, le=20)
    backoff_seconds: int = Field(default=30, ge=0, le=3600)
    run_after: str | None = Field(default=None, max_length=40)
    idempotency_key: str | None = Field(default=None, max_length=200)
    depends_on: list[str] = Field(default_factory=list)


class WorkerRegister(StrictModel):
    name: str = Field(min_length=2, max_length=120)
    kind: Literal["worker", "ai", "automation", "scheduler", "monitor"] = "worker"
    concurrency_limit: int = Field(default=4, ge=1, le=200)
    hostname: str = Field(default="", max_length=160)
    version: str = Field(default="", max_length=40)
    metadata: dict[str, Any] = Field(default_factory=dict)


class WorkerHeartbeat(StrictModel):
    active_jobs: int | None = Field(default=None, ge=0, le=10000)


class WorkerStatus(StrictModel):
    status: Literal["online", "draining", "offline"]


class CapacityPolicyUpsert(StrictModel):
    policy_id: str | None = Field(default=None, max_length=64)
    name: str = Field(default="Default queue", max_length=120)
    queue: str = Field(default="default", max_length=60)
    min_workers: int = Field(default=1, ge=0, le=1000)
    max_workers: int = Field(default=4, ge=0, le=1000)
    target_queue_depth: int = Field(default=10, ge=1, le=100000)
    scale_up_threshold: float = Field(default=0.8, ge=0, le=10)
    scale_down_threshold: float = Field(default=0.2, ge=0, le=10)
    enabled: bool = True


class AssessmentCreate(StrictModel):
    company_name: str = Field(min_length=2, max_length=160)
    industry: str = Field(default="", max_length=120)
    company_size: str = Field(default="", max_length=60)
    goals: list[str] = Field(default_factory=list)
    tools: list[str] = Field(default_factory=list)
    processes: list[str] = Field(default_factory=list)
    pain_points: list[str] = Field(default_factory=list)
    notes: str = Field(default="", max_length=4000)


class AssessmentUpdate(StrictModel):
    company_name: str | None = Field(default=None, min_length=2, max_length=160)
    industry: str | None = Field(default=None, max_length=120)
    company_size: str | None = Field(default=None, max_length=60)
    goals: list[str] | None = None
    tools: list[str] | None = None
    processes: list[str] | None = None
    pain_points: list[str] | None = None
    notes: str | None = Field(default=None, max_length=4000)


class IntegrationCreate(StrictModel):
    name: str = Field(min_length=2, max_length=120)
    kind: Literal["manual", "webhook", "openai_compatible", "ollama", "email", "storage", "crm"] = "manual"
    provider: str = Field(default="", max_length=120)
    config: dict[str, Any] = Field(default_factory=dict)
    credential_env: str = Field(default="", max_length=120)


class IntegrationUpdate(StrictModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    provider: str | None = Field(default=None, max_length=120)
    status: Literal["configured", "connected", "degraded", "error", "disabled"] | None = None
    config: dict[str, Any] | None = None
    credential_env: str | None = Field(default=None, max_length=120)


class DataSourceCreate(StrictModel):
    name: str = Field(min_length=2, max_length=120)
    kind: Literal["manual", "import", "crm", "integration", "webhook"] = "manual"
    owner: str = Field(default="", max_length=120)
    freshness_seconds: int | None = Field(default=None, ge=0, le=315360000)
    verified: bool = False
    confidence: float = Field(default=0, ge=0, le=1)
    notes: str = Field(default="", max_length=2000)


class DataSourceUpdate(StrictModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    owner: str | None = Field(default=None, max_length=120)
    freshness_seconds: int | None = Field(default=None, ge=0, le=315360000)
    verified: bool | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    notes: str | None = Field(default=None, max_length=2000)
    mark_synced: bool = False


class DataIssueCreate(StrictModel):
    source_id: str | None = Field(default=None, max_length=64)
    issue_type: Literal["stale", "duplicate", "missing", "conflict", "unverified", "corrected"]
    severity: Literal["info", "warning", "critical"] = "warning"
    description: str = Field(default="", max_length=2000)


class OutcomeCreate(StrictModel):
    title: str = Field(min_length=3, max_length=200)
    description: str = Field(default="", max_length=4000)
    service_order_id: str | None = Field(default=None, max_length=64)
    acceptance_criteria: list[str] = Field(default_factory=list)


class OutcomeCheckCreate(StrictModel):
    criterion: str = Field(min_length=2, max_length=300)
    required: bool = True


class OutcomeCheckRecord(StrictModel):
    status: Literal["pending", "pass", "fail", "waived"]
    evidence_ref: str = Field(default="", max_length=2000)
    checked_by: str = Field(default="owner", max_length=120)


class OutcomeVerify(StrictModel):
    verified_by: str = Field(default="owner", max_length=120)


class OutcomeFail(StrictModel):
    note: str = Field(default="", max_length=4000)


class MetricSnapshotCreate(StrictModel):
    metric: str = Field(min_length=1, max_length=120)
    value: float | None = None
    unit: str = Field(default="", max_length=40)
    period_start: str | None = Field(default=None, max_length=40)
    period_end: str | None = Field(default=None, max_length=40)
    source: str = Field(default="derived", max_length=60)
    note: str = Field(default="", max_length=500)


class InvoiceCreate(StrictModel):
    amount_cents: int = Field(ge=0, le=100000000)
    currency: str = Field(default="USD", max_length=8)
    description: str = Field(default="", max_length=1000)
    period_start: str | None = Field(default=None, max_length=40)
    period_end: str | None = Field(default=None, max_length=40)
    due_at: str | None = Field(default=None, max_length=40)


class InvoicePay(StrictModel):
    provider_ref: str | None = Field(default=None, max_length=200)


class EntitlementSet(StrictModel):
    feature_key: str = Field(min_length=1, max_length=120)
    enabled: bool = True
    limit_value: int = Field(default=-1, ge=-1, le=100000000)
