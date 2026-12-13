"""AI customer response system API (Phase 6).

All routes are workspace-scoped through the existing tenancy helpers. Reads
require ``lead.read``; capturing an inquiry and generating a draft require
``lead.write``; approving or rejecting a draft requires ``approval.decide``.
No route sends an external message: drafts are local artifacts only.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from ..leadflow.inquiry_models import (
    InquiryCreate,
    InquiryDraftDecision,
    InquiryDraftRequest,
)
from ..leadflow.inquiry_service import (
    DraftNotFound,
    InquiryNotFound,
    create_inquiry,
    decide_draft,
    escalation_queue,
    generate_inquiry_draft,
    get_draft,
    get_inquiry,
    list_drafts,
    list_inquiries,
)
from ..tenancy import require_permission
from .deps import get_db, get_provider, get_runtime_settings

router = APIRouter(prefix="/inquiries", tags=["inquiries"])


def _raise_http(exc: Exception) -> None:
    if isinstance(exc, (InquiryNotFound, DraftNotFound)):
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if isinstance(exc, ValueError):
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    raise exc


@router.get("")
def inquiries_list(
    request: Request,
    status: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=100, ge=1, le=300),
):
    workspace_id = require_permission(request, "lead.read")
    inquiries = list_inquiries(
        get_db(request), workspace_id, status=status, limit=limit
    )
    return {"inquiries": inquiries, "total": len(inquiries)}


@router.post("", status_code=201)
def inquiry_create(payload: InquiryCreate, request: Request):
    workspace_id = require_permission(request, "lead.write")
    try:
        return create_inquiry(
            get_db(request),
            workspace_id,
            payload.model_dump(),
            created_by="owner",
        )
    except ValueError as exc:
        _raise_http(exc)
        raise  # unreachable


@router.get("/escalations")
def inquiry_escalations(
    request: Request,
    limit: int = Query(default=100, ge=1, le=200),
):
    workspace_id = require_permission(request, "lead.read")
    rows = escalation_queue(get_db(request), workspace_id, limit=limit)
    return {"escalations": rows, "total": len(rows)}


@router.get("/drafts")
def inquiry_drafts_list(
    request: Request,
    inquiry_id: str | None = Query(default=None, max_length=64),
    status: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=100, ge=1, le=300),
):
    workspace_id = require_permission(request, "lead.read")
    drafts = list_drafts(
        get_db(request),
        workspace_id,
        inquiry_id=inquiry_id,
        status=status,
        limit=limit,
    )
    return {"drafts": drafts, "total": len(drafts)}


@router.get("/drafts/{draft_id}")
def inquiry_draft_detail(draft_id: str, request: Request):
    workspace_id = require_permission(request, "lead.read")
    try:
        return get_draft(get_db(request), workspace_id, draft_id)
    except DraftNotFound as exc:
        _raise_http(exc)
        raise  # unreachable


@router.post("/drafts/{draft_id}/decision")
def inquiry_draft_decision(
    draft_id: str, payload: InquiryDraftDecision, request: Request
):
    workspace_id = require_permission(request, "approval.decide")
    try:
        return decide_draft(
            get_db(request),
            workspace_id,
            draft_id,
            payload.decision,
            payload.note,
            payload.decided_by,
        )
    except (DraftNotFound, ValueError) as exc:
        _raise_http(exc)
        raise  # unreachable


@router.get("/{inquiry_id}")
def inquiry_detail(inquiry_id: str, request: Request):
    workspace_id = require_permission(request, "lead.read")
    try:
        return get_inquiry(get_db(request), workspace_id, inquiry_id)
    except InquiryNotFound as exc:
        _raise_http(exc)
        raise  # unreachable


@router.post("/{inquiry_id}/draft", status_code=201)
async def inquiry_generate_draft(
    inquiry_id: str, payload: InquiryDraftRequest, request: Request
):
    workspace_id = require_permission(request, "lead.write")
    provider = get_provider(request, task_kind="customer_response", complexity="normal")
    try:
        return await generate_inquiry_draft(
            get_db(request),
            workspace_id,
            inquiry_id,
            use_ai=payload.use_ai,
            tone=payload.tone,
            max_knowledge_items=payload.max_knowledge_items,
            provider=provider,
            settings=get_runtime_settings(request),
        )
    except (InquiryNotFound, ValueError) as exc:
        _raise_http(exc)
        raise  # unreachable
