"""Plan, usage and simulated-billing endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from ..platform_models import EntitlementSet, InvoiceCreate, InvoicePay
from ..saas_models import SubscribeRequest
from ..services import entitlements, invoices
from ..services.billing import billing_status
from ..services.subscriptions import (
    PlanLimitExceeded,
    PlanNotFound,
    billing_events,
    change_plan,
    list_plans,
    subscription_public,
    usage_events,
    usage_summary,
)
from ..tenancy import get_workspace_id, require_permission
from .deps import get_db

router = APIRouter(prefix="/billing", tags=["billing"])


@router.get("/status")
def status():
    return billing_status()


@router.get("/plans")
def plans(request: Request):
    with get_db(request).session() as conn:
        return {"plans": list_plans(conn), "billing": billing_status()}


@router.get("/subscription")
def subscription(request: Request):
    workspace_id = get_workspace_id(request)
    with get_db(request).session() as conn:
        try:
            data = subscription_public(conn, workspace_id)
        except PlanNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    data["billing"] = billing_status()
    return data


@router.get("/usage")
def usage(request: Request):
    workspace_id = get_workspace_id(request)
    with get_db(request).session() as conn:
        return usage_summary(conn, workspace_id)


@router.get("/events")
def events(
    request: Request,
    limit: int = Query(default=100, ge=1, le=300),
):
    workspace_id = get_workspace_id(request)
    with get_db(request).session() as conn:
        return {"events": billing_events(conn, workspace_id, limit)}


@router.get("/usage-events")
def usage_event_list(
    request: Request,
    limit: int = Query(default=100, ge=1, le=300),
):
    workspace_id = get_workspace_id(request)
    with get_db(request).session() as conn:
        return {"events": usage_events(conn, workspace_id, limit)}


@router.post("/subscribe")
def subscribe(payload: SubscribeRequest, request: Request):
    workspace_id = require_permission(request, "billing.manage")
    with get_db(request).session() as conn:
        try:
            data = change_plan(
                conn,
                workspace_id,
                payload.plan_id,
                billing_mode=getattr(request.app.state, "billing_mode", "simulated"),
            )
        except PlanNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PlanLimitExceeded as exc:
            raise HTTPException(status_code=402, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    data["billing"] = billing_status()
    return data


# ---------------------------------------------------------------------------
# Entitlements (additive, plan-derived)
# ---------------------------------------------------------------------------


@router.get("/entitlements")
def entitlement_list(request: Request):
    workspace_id = get_workspace_id(request)
    return entitlements.summary(get_db(request), workspace_id)


@router.post("/entitlements")
def entitlement_set(payload: EntitlementSet, request: Request):
    workspace_id = require_permission(request, "billing.manage")
    try:
        data = entitlements.set_entitlement(
            get_db(request),
            workspace_id,
            feature_key=payload.feature_key,
            enabled=payload.enabled,
            limit_value=payload.limit_value,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return data


# ---------------------------------------------------------------------------
# Simulated invoices
# ---------------------------------------------------------------------------


@router.get("/invoices")
def invoice_list(request: Request, limit: int = Query(default=100, ge=1, le=300)):
    workspace_id = get_workspace_id(request)
    db = get_db(request)
    return {
        "summary": invoices.summary(db, workspace_id),
        "invoices": invoices.list_invoices(db, workspace_id, limit=limit),
    }


@router.post("/invoices", status_code=201)
def invoice_create(payload: InvoiceCreate, request: Request):
    workspace_id = require_permission(request, "billing.manage")
    return invoices.create_invoice(get_db(request), workspace_id, **payload.model_dump())


@router.get("/invoices/{invoice_id}")
def invoice_get(invoice_id: str, request: Request):
    workspace_id = get_workspace_id(request)
    try:
        return invoices.get_invoice(get_db(request), workspace_id, invoice_id)
    except invoices.InvoiceNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/invoices/{invoice_id}/pay")
def invoice_pay(invoice_id: str, payload: InvoicePay, request: Request):
    workspace_id = require_permission(request, "billing.manage")
    try:
        return invoices.mark_paid(
            get_db(request), workspace_id, invoice_id, provider_ref=payload.provider_ref
        )
    except invoices.InvoiceNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except invoices.InvoiceConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/invoices/{invoice_id}/void")
def invoice_void(invoice_id: str, request: Request):
    workspace_id = require_permission(request, "billing.manage")
    try:
        return invoices.void_invoice(get_db(request), workspace_id, invoice_id)
    except invoices.InvoiceNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except invoices.InvoiceConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
