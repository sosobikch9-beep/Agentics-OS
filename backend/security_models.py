"""Request models for the Phase 10 security and privacy API.

All models inherit :class:`~backend.models.StrictModel`, so unknown fields are
rejected rather than silently accepted. No model accepts a secret *value*: the
secret registry only ever stores an environment-variable reference name.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .models import StrictModel

Classification = Literal["public", "internal", "confidential", "restricted"]
RetentionAction = Literal["delete", "anonymize"]
PrivacyKind = Literal["export", "deletion", "rectification"]
PrivacyDecision = Literal["approve", "reject", "hold", "release"]
SecretKind = Literal["env", "provider", "integration"]
RotationStage = Literal["start", "complete"]
ThreatRisk = Literal["low", "medium", "high", "critical"]
ThreatTestStatus = Literal["not_tested", "partial", "tested"]
ThreatRemediation = Literal["open", "in_progress", "mitigated", "accepted"]
ReportType = Literal["posture", "privacy", "access"]
PrivacyFramework = Literal["gdpr", "uk_gdpr", "ccpa", "pipeda"]


class DataAssetCreate(StrictModel):
    name: str = Field(min_length=2, max_length=160)
    category: str = Field(default="operational", max_length=80)
    classification: Classification = "internal"
    source_table: str = Field(default="", max_length=80)
    contains_personal_data: bool = False
    lawful_basis: str = Field(default="", max_length=200)
    retention_policy_id: str | None = Field(default=None, max_length=64)
    notes: str = Field(default="", max_length=1000)


class DataAssetUpdate(StrictModel):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    category: str | None = Field(default=None, max_length=80)
    classification: Classification | None = None
    source_table: str | None = Field(default=None, max_length=80)
    contains_personal_data: bool | None = None
    lawful_basis: str | None = Field(default=None, max_length=200)
    retention_policy_id: str | None = Field(default=None, max_length=64)
    notes: str | None = Field(default=None, max_length=1000)


class RetentionPolicyCreate(StrictModel):
    name: str = Field(min_length=2, max_length=160)
    data_category: str = Field(default="", max_length=80)
    target_table: str = Field(min_length=1, max_length=80)
    retention_days: int = Field(default=365, ge=1, le=36500)
    action: RetentionAction = "delete"
    legal_basis: str = Field(default="", max_length=200)
    enabled: bool = True


class RetentionPolicyUpdate(StrictModel):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    retention_days: int | None = Field(default=None, ge=1, le=36500)
    legal_basis: str | None = Field(default=None, max_length=200)
    enabled: bool | None = None


class RetentionRunRequest(StrictModel):
    dry_run: bool = True


class PrivacyRequestCreate(StrictModel):
    kind: PrivacyKind
    subject_email: str = Field(min_length=3, max_length=254)
    notes: str = Field(default="", max_length=2000)
    legal_hold: bool = False


class PrivacyDecisionRequest(StrictModel):
    decision: PrivacyDecision
    notes: str = Field(default="", max_length=2000)


class SecretCreate(StrictModel):
    name: str = Field(min_length=2, max_length=120)
    reference: str = Field(min_length=1, max_length=120)
    kind: SecretKind = "env"
    provider_id: str | None = Field(default=None, max_length=64)
    integration_id: str | None = Field(default=None, max_length=64)
    rotation_due_days: int = Field(default=90, ge=1, le=3650)


class SecretRotateRequest(StrictModel):
    stage: RotationStage
    notes: str = Field(default="", max_length=200)


class ThreatUpdate(StrictModel):
    risk_rating: ThreatRisk | None = None
    test_status: ThreatTestStatus | None = None
    remediation_status: ThreatRemediation | None = None
    remediation_notes: str | None = Field(default=None, max_length=2000)
    existing_protection: str | None = Field(default=None, max_length=2000)
    missing_protection: str | None = Field(default=None, max_length=2000)
    assessed: bool | None = None


class SecurityReportRequest(StrictModel):
    report_type: ReportType = "posture"


class SecuritySettingsUpdate(StrictModel):
    privacy_frameworks: list[PrivacyFramework] | None = None
    session_timeout_days: int | None = Field(default=None, ge=1, le=365)
    retention_dry_run: bool | None = None
    data_export_enabled: bool | None = None
    deletion_enabled: bool | None = None
