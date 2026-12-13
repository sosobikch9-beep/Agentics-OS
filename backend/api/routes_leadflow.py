"""AI LeadFlow customer onboarding endpoints.

Every route is workspace-scoped through the existing tenancy helpers and
permission checks. Reads require ``settings.read``; writes require
``settings.write``. Knowledge access defaults to approved entries only.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from ..leadflow.models import (
    AutonomyConfigUpdate,
    BusinessProfileUpdate,
    CommunicationConfigUpdate,
    FollowUpPolicyUpdate,
    KnowledgeItemCreate,
    KnowledgeItemUpdate,
    LeadQualificationConfigUpdate,
    OnboardingUpdate,
)
from ..leadflow.service import (
    OnboardingNotFound,
    create_knowledge,
    delete_knowledge,
    get_onboarding,
    list_knowledge,
    qualification_criteria_for_workspace,
    update_knowledge,
    update_onboarding,
)
from ..tenancy import require_permission
from .deps import get_db

router = APIRouter(prefix="/leadflow", tags=["leadflow"])


def _safe(call):
    try:
        return call()
    except OnboardingNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/onboarding")
def read_onboarding(request: Request):
    workspace_id = require_permission(request, "settings.read")
    return _safe(lambda: get_onboarding(get_db(request), workspace_id))


@router.put("/onboarding")
def save_onboarding(payload: OnboardingUpdate, request: Request):
    workspace_id = require_permission(request, "settings.write")
    return _safe(
        lambda: update_onboarding(get_db(request), workspace_id, payload)
    )


@router.post("/onboarding/complete")
def complete_onboarding(request: Request):
    workspace_id = require_permission(request, "settings.write")
    return _safe(
        lambda: update_onboarding(
            get_db(request),
            workspace_id,
            OnboardingUpdate(status="complete"),
        )
    )


@router.get("/business-profile")
def read_business_profile(request: Request):
    workspace_id = require_permission(request, "settings.read")
    return _safe(
        lambda: _section(get_onboarding(get_db(request), workspace_id), "business")
    )


@router.put("/business-profile")
def save_business_profile(payload: BusinessProfileUpdate, request: Request):
    workspace_id = require_permission(request, "settings.write")
    return _safe(
        lambda: update_onboarding(
            get_db(request),
            workspace_id,
            OnboardingUpdate(business=payload),
        )
    )


@router.get("/communication")
def read_communication(request: Request):
    workspace_id = require_permission(request, "settings.read")
    return _safe(
        lambda: _section(get_onboarding(get_db(request), workspace_id), "communication")
    )


@router.put("/communication")
def save_communication(payload: CommunicationConfigUpdate, request: Request):
    workspace_id = require_permission(request, "settings.write")
    return _safe(
        lambda: update_onboarding(
            get_db(request),
            workspace_id,
            OnboardingUpdate(communication=payload),
        )
    )


@router.get("/qualification")
def read_qualification(request: Request):
    workspace_id = require_permission(request, "settings.read")
    return _safe(
        lambda: _section(get_onboarding(get_db(request), workspace_id), "qualification")
    )


@router.put("/qualification")
def save_qualification(payload: LeadQualificationConfigUpdate, request: Request):
    workspace_id = require_permission(request, "settings.write")
    return _safe(
        lambda: update_onboarding(
            get_db(request),
            workspace_id,
            OnboardingUpdate(qualification=payload),
        )
    )


@router.get("/qualification-criteria")
def read_qualification_criteria(request: Request):
    """Return onboarding rules translated into the existing scorer shape."""

    workspace_id = require_permission(request, "settings.read")
    return _safe(
        lambda: qualification_criteria_for_workspace(get_db(request), workspace_id)
    )


@router.get("/follow-up")
def read_follow_up(request: Request):
    workspace_id = require_permission(request, "settings.read")
    return _safe(
        lambda: _section(get_onboarding(get_db(request), workspace_id), "follow_up")
    )


@router.put("/follow-up")
def save_follow_up(payload: FollowUpPolicyUpdate, request: Request):
    workspace_id = require_permission(request, "settings.write")
    return _safe(
        lambda: update_onboarding(
            get_db(request),
            workspace_id,
            OnboardingUpdate(follow_up=payload),
        )
    )


@router.get("/autonomy")
def read_autonomy(request: Request):
    workspace_id = require_permission(request, "settings.read")
    return _safe(
        lambda: _section(get_onboarding(get_db(request), workspace_id), "autonomy")
    )


@router.put("/autonomy")
def save_autonomy(payload: AutonomyConfigUpdate, request: Request):
    workspace_id = require_permission(request, "settings.write")
    return _safe(
        lambda: update_onboarding(
            get_db(request),
            workspace_id,
            OnboardingUpdate(autonomy=payload),
        )
    )


@router.get("/knowledge")
def read_knowledge(
    request: Request,
    kind: str | None = Query(default=None, max_length=40),
    approved_only: bool = Query(default=True),
):
    workspace_id = require_permission(request, "settings.read")
    return _safe(
        lambda: {
            "items": list_knowledge(
                get_db(request),
                workspace_id,
                kind=kind,
                approved_only=approved_only,
            )
        }
    )


@router.post("/knowledge", status_code=201)
def add_knowledge(payload: KnowledgeItemCreate, request: Request):
    workspace_id = require_permission(request, "settings.write")
    return _safe(lambda: create_knowledge(get_db(request), workspace_id, payload))


@router.patch("/knowledge/{item_id}")
def edit_knowledge(item_id: str, payload: KnowledgeItemUpdate, request: Request):
    workspace_id = require_permission(request, "settings.write")
    return _safe(
        lambda: update_knowledge(get_db(request), workspace_id, item_id, payload)
    )


@router.delete("/knowledge/{item_id}")
def remove_knowledge(item_id: str, request: Request):
    workspace_id = require_permission(request, "settings.write")
    return _safe(
        lambda: {
            "deleted": delete_knowledge(get_db(request), workspace_id, item_id),
            "id": item_id,
        }
    )


def _section(onboarding: dict, key: str):
    profile = onboarding.get("profile", {})
    if key == "business":
        value = {
            field: profile.get(field)
            for field in (
                "business_name",
                "website",
                "industry",
                "country",
                "service_regions",
                "business_description",
                "services_offered",
                "operating_hours",
                "public_contact_channels",
            )
        }
    else:
        value = profile.get(key, {})
    return {
        key: value,
        "completion": profile.get("completion", {}),
    }
