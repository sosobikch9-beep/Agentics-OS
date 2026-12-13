"""Lead generation, campaign, and draft-only outreach endpoints.

The application factory adds these routes under ``/api``; paths here start with
``/leads``, ``/campaigns``, and ``/outreach``. Every lookup is workspace-scoped
by :func:`backend.tenancy.get_workspace_id`.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from ..tenancy import get_workspace_id, require_permission
from .deps import get_db, get_provider, get_runtime_settings
from ..leads.models import (
    CampaignCreate,
    CampaignLeadRequest,
    CampaignUpdate,
    CsvImportRequest,
    DiscoveryRequest,
    EnrichRequest,
    LeadCreate,
    LeadUpdate,
    OutreachDecision,
    OutreachRequest,
    QualifyRequest,
)
from ..leads.providers import ProviderUnavailable, discovery_availability
from ..services.subscriptions import PlanLimitExceeded, check_limit, record_usage
from ..leads.services import (
    CampaignNotFound,
    DraftNotFound,
    DuplicateError,
    LeadNotFound,
    add_lead_to_campaign,
    create_campaign,
    create_lead,
    create_outreach_draft,
    decide_outreach,
    delete_lead,
    discover_leads,
    enrich_lead,
    get_campaign,
    get_lead,
    import_csv,
    list_analytics,
    list_campaign_leads,
    list_campaigns,
    list_leads,
    list_outreach,
    qualify_lead,
    update_campaign,
    update_lead,
)

router = APIRouter(tags=["leads"])


# ---------------------------------------------------------------------------
# Leads
# ---------------------------------------------------------------------------


@router.get("/leads")
def leads_list(
    request: Request,
    q: str | None = Query(default=None, max_length=200),
    stage: str | None = Query(default=None, max_length=40),
    status: str | None = Query(default=None, max_length=40),
    verification_status: str | None = Query(default=None, max_length=40),
    source_type: str | None = Query(default=None, max_length=40),
    campaign_id: str | None = Query(default=None, max_length=64),
    min_score: int | None = Query(default=None, ge=0, le=100),
    max_score: int | None = Query(default=None, ge=0, le=100),
    limit: int = Query(default=100, ge=1, le=300),
    offset: int = Query(default=0, ge=0),
):
    rows = list_leads(
        get_db(request),
        get_workspace_id(request),
        {
            "q": q,
            "stage": stage,
            "status": status,
            "verification_status": verification_status,
            "source_type": source_type,
            "campaign_id": campaign_id,
            "min_score": min_score,
            "max_score": max_score,
            "limit": limit,
            "offset": offset,
        },
    )
    return {"leads": rows, "total": len(rows)}


@router.post("/leads", status_code=201)
def lead_create(payload: LeadCreate, request: Request):
    db = get_db(request)
    workspace_id = require_permission(request, "lead.write")
    try:
        with db.session() as conn:
            check_limit(conn, workspace_id, "leads", 1)
        result = create_lead(db, workspace_id, payload.model_dump())
        with db.session() as conn:
            record_usage(conn, workspace_id, "leads", 1, metadata={"lead_id": result.get("id")})
        return result
    except PlanLimitExceeded as exc:
        raise HTTPException(status_code=402, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/leads/analytics")
def leads_analytics(request: Request):
    return list_analytics(get_db(request), get_workspace_id(request))


@router.get("/leads/providers")
def leads_providers(request: Request):
    return discovery_availability(get_runtime_settings(request))


@router.post("/leads/import", status_code=201)
def leads_import(payload: CsvImportRequest, request: Request):
    db = get_db(request)
    workspace_id = require_permission(request, "lead.write")
    try:
        with db.session() as conn:
            check_limit(conn, workspace_id, "leads", 1)
        result = import_csv(
            db,
            workspace_id,
            payload.csv_text,
            source_name=payload.source_name,
        )
        created = int(result.get("created") or result.get("imported") or 0)
        if created:
            with db.session() as conn:
                record_usage(conn, workspace_id, "leads", created, metadata={"source": "csv"})
        return result
    except PlanLimitExceeded as exc:
        raise HTTPException(status_code=402, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/leads/discover")
async def leads_discover(payload: DiscoveryRequest, request: Request):
    db = get_db(request)
    workspace_id = require_permission(request, "lead.write")
    try:
        with db.session() as conn:
            check_limit(conn, workspace_id, "leads", 1)
        result = await discover_leads(
            db,
            workspace_id,
            payload.provider,
            payload.query,
            payload.limit,
            get_runtime_settings(request),
        )
        created = int(result.get("created") or len(result.get("leads") or []))
        if created:
            with db.session() as conn:
                record_usage(
                    conn,
                    workspace_id,
                    "leads",
                    created,
                    metadata={"source": "discovery", "provider": payload.provider},
                )
        return result
    except PlanLimitExceeded as exc:
        raise HTTPException(status_code=402, detail=str(exc)) from exc
    except ProviderUnavailable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/leads/{lead_id}")
def lead_detail(lead_id: str, request: Request):
    try:
        return get_lead(get_db(request), get_workspace_id(request), lead_id)
    except LeadNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/leads/{lead_id}")
def lead_update(lead_id: str, payload: LeadUpdate, request: Request):
    workspace_id = require_permission(request, "lead.write")
    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update.")
    try:
        return update_lead(
            get_db(request),
            workspace_id,
            lead_id,
            updates,
        )
    except LeadNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete("/leads/{lead_id}")
def lead_delete(lead_id: str, request: Request):
    workspace_id = require_permission(request, "lead.write")
    try:
        delete_lead(get_db(request), workspace_id, lead_id)
    except LeadNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"deleted": True, "id": lead_id}


@router.post("/leads/{lead_id}/enrich")
async def lead_enrich(lead_id: str, payload: EnrichRequest, request: Request):
    workspace_id = require_permission(request, "lead.write")
    try:
        return await enrich_lead(
            get_db(request),
            workspace_id,
            lead_id,
            payload.provider,
            get_runtime_settings(request),
        )
    except LeadNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ProviderUnavailable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/leads/{lead_id}/qualify")
async def lead_qualify(lead_id: str, payload: QualifyRequest, request: Request):
    workspace_id = require_permission(request, "lead.write")
    provider = get_provider(request) if payload.use_ai else None
    try:
        return await qualify_lead(
            get_db(request),
            workspace_id,
            lead_id,
            payload.criteria.model_dump(),
            payload.use_ai,
            provider,
            get_runtime_settings(request),
        )
    except LeadNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Campaigns
# ---------------------------------------------------------------------------


@router.get("/campaigns")
def campaigns_list(
    request: Request,
    status: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=100, ge=1, le=300),
    offset: int = Query(default=0, ge=0),
):
    rows = list_campaigns(
        get_db(request),
        get_workspace_id(request),
        {"status": status, "limit": limit, "offset": offset},
    )
    return {"campaigns": rows, "total": len(rows)}


@router.post("/campaigns", status_code=201)
def campaign_create(payload: CampaignCreate, request: Request):
    db = get_db(request)
    workspace_id = require_permission(request, "campaign.write")
    try:
        with db.session() as conn:
            check_limit(conn, workspace_id, "campaigns", 1)
        result = create_campaign(db, workspace_id, payload.model_dump())
        with db.session() as conn:
            record_usage(
                conn, workspace_id, "campaigns", 1, metadata={"campaign_id": result.get("id")}
            )
        return result
    except PlanLimitExceeded as exc:
        raise HTTPException(status_code=402, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/campaigns/{campaign_id}")
def campaign_detail(campaign_id: str, request: Request):
    try:
        return get_campaign(get_db(request), get_workspace_id(request), campaign_id)
    except CampaignNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/campaigns/{campaign_id}")
def campaign_update(campaign_id: str, payload: CampaignUpdate, request: Request):
    workspace_id = require_permission(request, "campaign.write")
    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update.")
    try:
        return update_campaign(
            get_db(request),
            workspace_id,
            campaign_id,
            updates,
        )
    except CampaignNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/campaigns/{campaign_id}/leads", status_code=201)
def campaign_add_lead(
    campaign_id: str, payload: CampaignLeadRequest, request: Request
):
    workspace_id = require_permission(request, "campaign.write")
    try:
        return add_lead_to_campaign(
            get_db(request),
            workspace_id,
            campaign_id,
            payload.lead_id,
            payload.stage,
        )
    except (CampaignNotFound, LeadNotFound) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except DuplicateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/campaigns/{campaign_id}/leads")
def campaign_leads(campaign_id: str, request: Request):
    try:
        rows = list_campaign_leads(
            get_db(request), get_workspace_id(request), campaign_id
        )
    except CampaignNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"leads": rows, "total": len(rows)}


# ---------------------------------------------------------------------------
# Outreach (draft-only)
# ---------------------------------------------------------------------------


@router.get("/outreach")
def outreach_list(
    request: Request,
    status: str | None = Query(default=None, max_length=40),
    lead_id: str | None = Query(default=None, max_length=64),
    campaign_id: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=100, ge=1, le=300),
    offset: int = Query(default=0, ge=0),
):
    rows = list_outreach(
        get_db(request),
        get_workspace_id(request),
        {
            "status": status,
            "lead_id": lead_id,
            "campaign_id": campaign_id,
            "limit": limit,
            "offset": offset,
        },
    )
    return {"drafts": rows, "total": len(rows)}


@router.post("/outreach", status_code=201)
async def outreach_create(payload: OutreachRequest, request: Request):
    workspace_id = require_permission(request, "lead.write")
    provider = get_provider(request) if payload.use_ai else None
    try:
        return await create_outreach_draft(
            get_db(request),
            workspace_id,
            payload.campaign_id,
            payload.lead_id,
            payload.tone,
            provider,
            get_runtime_settings(request),
        )
    except (LeadNotFound, CampaignNotFound) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ProviderUnavailable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/outreach/{draft_id}/decision")
def outreach_decision(
    draft_id: str, payload: OutreachDecision, request: Request
):
    workspace_id = require_permission(request, "approval.decide")
    try:
        return decide_outreach(
            get_db(request),
            workspace_id,
            draft_id,
            payload.decision,
            payload.note,
            payload.decided_by,
        )
    except DraftNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
