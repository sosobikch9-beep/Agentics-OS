"""Reusable, versioned AI LeadFlow automation templates.

Templates are *definitions*, not a second workflow engine. Each step names an
existing tool from :mod:`backend.services.tool_registry`; the runner in
``template_runner.py`` executes those steps through the existing execution
layer so every call is permission-checked, autonomy-checked, audited, and
recorded in ``workflow_steps``.

No template sends email, SMS, or any external message. Draft/follow-up steps
are local-only and always report ``sent: False``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from pydantic import Field, ValidationError, model_validator

from ..models import LeadStage, StrictModel

# ---------------------------------------------------------------------------
# Input / configuration models
# ---------------------------------------------------------------------------

class LeadCaptureInput(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    legal_name: str | None = Field(default=None, max_length=200)
    domain: str | None = Field(default=None, max_length=253)
    website: str | None = Field(default=None, max_length=500)
    industry: str | None = Field(default=None, max_length=120)
    country: str | None = Field(default=None, max_length=120)
    region: str | None = Field(default=None, max_length=120)
    city: str | None = Field(default=None, max_length=120)
    description: str = Field(default="", max_length=5000)
    contact_email: str | None = Field(default=None, max_length=320)
    contact_phone: str | None = Field(default=None, max_length=80)
    contact_name: str | None = Field(default=None, max_length=160)
    contact_role: str | None = Field(default=None, max_length=160)
    source_url: str | None = Field(default=None, max_length=1000)
    source_type: str = Field(default="api", max_length=40)


class LeadCaptureConfig(StrictModel):
    default_source_type: str = Field(default="api", max_length=40)
    source_label: str = Field(default="automation", max_length=120)
    reuse_domain_duplicates: bool = True


class LeadClassificationInput(StrictModel):
    lead_id: str = Field(min_length=1, max_length=64)


class LeadClassificationConfig(StrictModel):
    industries: list[str] = Field(default_factory=list, max_length=50)
    countries: list[str] = Field(default_factory=list, max_length=50)
    regions: list[str] = Field(default_factory=list, max_length=50)
    keywords: list[str] = Field(default_factory=list, max_length=50)
    services: list[str] = Field(default_factory=list, max_length=50)
    needs: list[str] = Field(default_factory=list, max_length=50)
    min_score: int | None = Field(default=None, ge=0, le=100)
    save_evidence: bool = True


class CrmManagementInput(StrictModel):
    lead_id: str | None = Field(default=None, max_length=64)
    name: str | None = Field(default=None, max_length=200)
    stage: LeadStage | None = None
    status: str | None = Field(default=None, max_length=40)
    owner_agent_id: str | None = Field(default=None, max_length=60)
    notes: str | None = Field(default=None, max_length=5000)
    activity_message: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def _require_target(self) -> "CrmManagementInput":
        if not (self.lead_id and self.lead_id.strip()) and not (
            self.name and self.name.strip()
        ):
            raise ValueError("Either lead_id or name is required to manage a CRM record.")
        return self


class CrmManagementConfig(StrictModel):
    default_stage: LeadStage = "discovered"


class ResponsePreparationInput(StrictModel):
    lead_id: str = Field(min_length=1, max_length=64)
    customer_question: str = Field(default="", max_length=4000)
    channel: str = Field(default="email", max_length=40)
    campaign_id: str | None = Field(default=None, max_length=64)
    tone: str = Field(default="professional", max_length=40)


class ResponsePreparationConfig(StrictModel):
    knowledge_kinds: list[str] = Field(default_factory=list, max_length=20)
    max_knowledge_items: int = Field(default=5, ge=1, le=20)
    acknowledge_without_answer: bool = True


class FollowUpPreparationInput(StrictModel):
    lead_id: str = Field(min_length=1, max_length=64)
    channel: str | None = Field(default=None, max_length=40)
    scheduled_for: str | None = Field(default=None, max_length=80)
    message_intent: str = Field(default="", max_length=1000)
    consent_confirmed: bool = False
    stop_reason: str | None = Field(default=None, max_length=500)


class FollowUpPreparationConfig(StrictModel):
    default_interval_hours: int = Field(default=24, ge=1, le=720)
    max_attempts_override: int | None = Field(default=None, ge=0, le=20)


# ---------------------------------------------------------------------------
# Step argument builders
# ---------------------------------------------------------------------------


def _validate_args(ctx: dict[str, Any]) -> dict[str, Any]:
    return {
        "template_id": ctx["template_id"],
        "input": ctx["input"],
        "config": ctx["config"],
    }


def _capture_args(ctx: dict[str, Any]) -> dict[str, Any]:
    data = dict(ctx["input"])
    config = ctx.get("config") or {}
    data.setdefault("source_type", config.get("default_source_type") or "api")
    return {
        "lead": data,
        "source_label": config.get("source_label") or "automation",
        "reuse_domain_duplicates": bool(config.get("reuse_domain_duplicates", True)),
    }


def _classification_args(ctx: dict[str, Any]) -> dict[str, Any]:
    config = dict(ctx.get("config") or {})
    data = ctx["input"]
    return {
        "lead_id": data["lead_id"],
        "overrides": {
            key: config.get(key)
            for key in (
                "industries",
                "countries",
                "regions",
                "keywords",
                "services",
                "needs",
                "min_score",
            )
            if config.get(key) not in (None, [], "")
        },
        "save_evidence": bool(config.get("save_evidence", True)),
    }


def _crm_upsert_args(ctx: dict[str, Any]) -> dict[str, Any]:
    data = ctx["input"]
    config = ctx.get("config") or {}
    return {
        "lead_id": data.get("lead_id"),
        "name": data.get("name"),
        "stage": data.get("stage") or config.get("default_stage") or "discovered",
        "status": data.get("status"),
        "owner_agent_id": data.get("owner_agent_id"),
        "notes": data.get("notes"),
    }


def _crm_activity_args(ctx: dict[str, Any]) -> dict[str, Any]:
    data = ctx["input"]
    outputs = ctx.get("outputs") or {}
    upserted = (outputs.get("crm_upsert") or {}).get("lead") or {}
    lead_id = data.get("lead_id") or upserted.get("id")
    message = data.get("activity_message") or "CRM record managed by an automation workflow."
    return {
        "lead_id": lead_id,
        "activity_type": "crm.automation",
        "message": message,
        "metadata": {"template_id": ctx["template_id"]},
    }


def _knowledge_args(ctx: dict[str, Any]) -> dict[str, Any]:
    config = ctx.get("config") or {}
    return {
        "kinds": config.get("knowledge_kinds") or [],
        "max_items": int(config.get("max_knowledge_items") or 5),
    }


def _response_args(ctx: dict[str, Any]) -> dict[str, Any]:
    data = ctx["input"]
    outputs = ctx.get("outputs") or {}
    knowledge = outputs.get("read_knowledge") or {}
    return {
        "lead_id": data["lead_id"],
        "customer_question": data.get("customer_question") or "",
        "channel": data.get("channel") or "email",
        "campaign_id": data.get("campaign_id"),
        "tone": data.get("tone") or "professional",
        "knowledge_ids": [item.get("id") for item in (knowledge.get("items") or []) if item.get("id")],
        "max_knowledge_items": int((ctx.get("config") or {}).get("max_knowledge_items") or 5),
    }


def _followup_args(ctx: dict[str, Any]) -> dict[str, Any]:
    data = ctx["input"]
    config = ctx.get("config") or {}
    return {
        "lead_id": data["lead_id"],
        "channel": data.get("channel"),
        "scheduled_for": data.get("scheduled_for"),
        "message_intent": data.get("message_intent") or "",
        "consent_confirmed": bool(data.get("consent_confirmed", False)),
        "stop_reason": data.get("stop_reason"),
        "default_interval_hours": int(config.get("default_interval_hours") or 24),
        "max_attempts_override": config.get("max_attempts_override"),
    }


# ---------------------------------------------------------------------------
# Template definitions
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TemplateStep:
    key: str
    name: str
    tool_name: str
    description: str
    build_args: Callable[[dict[str, Any]], dict[str, Any]]
    max_attempts: int = 1
    requires_approval: bool = False


@dataclass(frozen=True)
class AutomationTemplate:
    template_id: str
    name: str
    version: str
    description: str
    category: str
    autonomy_requirement: str
    safety_notes: tuple[str, ...]
    input_model: type[StrictModel]
    config_model: type[StrictModel]
    steps: tuple[TemplateStep, ...]
    tags: tuple[str, ...] = field(default_factory=tuple)

    @property
    def steps_by_key(self) -> dict[str, TemplateStep]:
        return {step.key: step for step in self.steps}

    def public(self) -> dict[str, Any]:
        return {
            "template_id": self.template_id,
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "category": self.category,
            "autonomy_requirement": self.autonomy_requirement,
            "safety_notes": list(self.safety_notes),
            "tags": list(self.tags),
            "input_schema": self.input_model.model_json_schema(),
            "config_schema": self.config_model.model_json_schema(),
            "steps": [
                {
                    "key": step.key,
                    "name": step.name,
                    "tool_name": step.tool_name,
                    "description": step.description,
                    "max_attempts": step.max_attempts,
                    "requires_approval": step.requires_approval,
                }
                for step in self.steps
            ],
            "external_actions": False,
            "sends_messages": False,
        }


class TemplateNotFound(LookupError):
    pass


class TemplateValidationError(ValueError):
    def __init__(self, template_id: str, errors: list[dict[str, Any]]):
        self.template_id = template_id
        self.errors = errors
        super().__init__(f"Invalid configuration for template '{template_id}'.")


TEMPLATES: dict[str, AutomationTemplate] = {}


def register(template: AutomationTemplate) -> AutomationTemplate:
    TEMPLATES[template.template_id] = template
    return template


def get_template(template_id: str) -> AutomationTemplate:
    template = TEMPLATES.get(template_id)
    if not template:
        raise TemplateNotFound(f"Unknown automation template: {template_id}")
    return template


def list_templates() -> list[AutomationTemplate]:
    return list(TEMPLATES.values())


def _format_errors(exc: ValidationError) -> list[dict[str, Any]]:
    return [
        {
            "loc": list(error.get("loc", [])),
            "msg": str(error.get("msg", "Invalid value.")),
            "type": str(error.get("type", "value_error")),
        }
        for error in exc.errors()
    ]


def validate_payload(
    template_id: str,
    input_data: dict[str, Any] | None,
    config: dict[str, Any] | None,
) -> dict[str, Any]:
    """Validate an input/config pair without executing anything."""

    template = get_template(template_id)
    errors: list[dict[str, Any]] = []
    parsed_input: dict[str, Any] | None = None
    parsed_config: dict[str, Any] | None = None
    try:
        parsed_input = template.input_model.model_validate(input_data or {}).model_dump()
    except ValidationError as exc:
        errors.extend({"section": "input", **item} for item in _format_errors(exc))
    try:
        parsed_config = template.config_model.model_validate(config or {}).model_dump()
    except ValidationError as exc:
        errors.extend({"section": "config", **item} for item in _format_errors(exc))
    return {
        "valid": not errors,
        "template_id": template.template_id,
        "template_version": template.version,
        "errors": errors,
        "input": parsed_input,
        "config": parsed_config,
    }


def parse_payload(
    template_id: str,
    input_data: dict[str, Any] | None,
    config: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    result = validate_payload(template_id, input_data, config)
    if not result["valid"]:
        raise TemplateValidationError(template_id, result["errors"])
    return result["input"] or {}, result["config"] or {}


# ---------------------------------------------------------------------------
# Initial templates
# ---------------------------------------------------------------------------

register(
    AutomationTemplate(
        template_id="lead_capture",
        name="Lead Capture",
        version="1.0.0",
        description=(
            "Validate and normalize an inbound lead, detect duplicates, store it in "
            "the correct workspace, and record its provenance."
        ),
        category="capture",
        autonomy_requirement="execute_reversible",
        safety_notes=(
            "Only stores data inside the current workspace.",
            "Strong domain duplicates are reused instead of duplicated.",
            "Never contacts the lead.",
        ),
        tags=("leads", "intake", "crm"),
        input_model=LeadCaptureInput,
        config_model=LeadCaptureConfig,
        steps=(
            TemplateStep(
                key="validate_input",
                name="Validate lead input",
                tool_name="leadflow.input.validate",
                description="Validate the submitted lead payload against the template schema.",
                build_args=_validate_args,
            ),
            TemplateStep(
                key="capture_lead",
                name="Normalize, deduplicate and store lead",
                tool_name="leadflow.lead.capture",
                description="Normalize the lead, detect duplicates, store it, and record provenance.",
                build_args=_capture_args,
                max_attempts=2,
            ),
        ),
    )
)

register(
    AutomationTemplate(
        template_id="lead_classification",
        name="Lead Classification",
        version="1.0.0",
        description=(
            "Read a stored lead, apply the workspace qualification rules through the "
            "existing qualification engine, and save the score, evidence and limitations."
        ),
        category="qualification",
        autonomy_requirement="execute_reversible",
        safety_notes=(
            "Uses the existing five-factor heuristic qualification engine.",
            "Saves limitations and evidence instead of inventing certainty.",
        ),
        tags=("leads", "qualification"),
        input_model=LeadClassificationInput,
        config_model=LeadClassificationConfig,
        steps=(
            TemplateStep(
                key="validate_input",
                name="Validate classification input",
                tool_name="leadflow.input.validate",
                description="Validate the lead reference and configuration.",
                build_args=_validate_args,
            ),
            TemplateStep(
                key="classify_lead",
                name="Classify lead with workspace rules",
                tool_name="leadflow.lead.classify",
                description="Apply the workspace qualification criteria and persist the result.",
                build_args=_classification_args,
                max_attempts=2,
            ),
        ),
    )
)

register(
    AutomationTemplate(
        template_id="crm_management",
        name="CRM Management",
        version="1.0.0",
        description=(
            "Create or update a CRM record, move it through a pipeline stage, and "
            "record the activity in the existing lead activity log."
        ),
        category="crm",
        autonomy_requirement="execute_reversible",
        safety_notes=(
            "Updates only records in the current workspace.",
            "Every pipeline change is recorded as a lead activity.",
        ),
        tags=("crm", "pipeline"),
        input_model=CrmManagementInput,
        config_model=CrmManagementConfig,
        steps=(
            TemplateStep(
                key="validate_input",
                name="Validate CRM input",
                tool_name="leadflow.input.validate",
                description="Validate the CRM target and field values.",
                build_args=_validate_args,
            ),
            TemplateStep(
                key="crm_upsert",
                name="Create or update CRM record",
                tool_name="leadflow.crm.upsert",
                description="Create the lead when needed, otherwise update stage/status/notes.",
                build_args=_crm_upsert_args,
                max_attempts=2,
                requires_approval=False,
            ),
            TemplateStep(
                key="crm_activity",
                name="Record CRM activity",
                tool_name="leadflow.crm.activity",
                description="Record the pipeline activity in the lead activity log.",
                build_args=_crm_activity_args,
                max_attempts=2,
            ),
        ),
    )
)

register(
    AutomationTemplate(
        template_id="customer_response_preparation",
        name="Customer Response Preparation",
        version="1.0.0",
        description=(
            "Read approved business knowledge and prepare a grounded response draft. "
            "Uncertain questions are escalated instead of answered with invented facts."
        ),
        category="response",
        autonomy_requirement="draft_recommend",
        safety_notes=(
            "Only approved knowledge may be used.",
            "Never invents prices, policies, or commitments.",
            "Never sends the message; drafts are stored locally with sent=False.",
            "Uncertain questions are escalated for human review.",
        ),
        tags=("responses", "knowledge", "drafts"),
        input_model=ResponsePreparationInput,
        config_model=ResponsePreparationConfig,
        steps=(
            TemplateStep(
                key="validate_input",
                name="Validate response input",
                tool_name="leadflow.input.validate",
                description="Validate the lead reference and response options.",
                build_args=_validate_args,
            ),
            TemplateStep(
                key="read_knowledge",
                name="Read approved business knowledge",
                tool_name="leadflow.knowledge.read",
                description="Read approved knowledge only; unapproved entries are never used.",
                build_args=_knowledge_args,
            ),
            TemplateStep(
                key="prepare_response",
                name="Prepare grounded response draft",
                tool_name="leadflow.response.draft",
                description="Create a local draft grounded in approved knowledge, or escalate.",
                build_args=_response_args,
                max_attempts=2,
            ),
        ),
    )
)

register(
    AutomationTemplate(
        template_id="follow_up_preparation",
        name="Follow-up Preparation",
        version="1.0.0",
        description=(
            "Evaluate the customer's follow-up policy, check consent and stop "
            "conditions, and create a scheduled/due follow-up record. No message is sent."
        ),
        category="follow_up",
        autonomy_requirement="execute_reversible",
        safety_notes=(
            "Respects the customer's follow-up policy and consent requirements.",
            "Suppressed follow-ups are recorded with a reason, not silently dropped.",
            "Never sends external communications in Phase 5.",
        ),
        tags=("follow-up", "policy", "consent"),
        input_model=FollowUpPreparationInput,
        config_model=FollowUpPreparationConfig,
        steps=(
            TemplateStep(
                key="validate_input",
                name="Validate follow-up input",
                tool_name="leadflow.input.validate",
                description="Validate the lead reference, consent flag, and schedule.",
                build_args=_validate_args,
            ),
            TemplateStep(
                key="prepare_follow_up",
                name="Evaluate policy and prepare follow-up",
                tool_name="leadflow.followup.prepare",
                description="Apply consent, stop conditions and attempt limits; record due/suppressed.",
                build_args=_followup_args,
                max_attempts=2,
            ),
        ),
    )
)
