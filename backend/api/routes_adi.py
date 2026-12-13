"""Agentics Distributed Intelligence (ADI) API.

Additive endpoints for multi-provider configuration, multi-server health,
intelligent routing, failover and usage. Every read is workspace-scoped and
requires a platform permission. Credentials are never accepted or returned as
values: only environment-variable names.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from ..platform_models import AiChatRequest, AiRouteRequest, ProviderCreate, ProviderUpdate, ServerCreate, ServerUpdate
from ..services import ai_router, ai_servers, providers
from ..tenancy import get_auth_session, get_workspace_id, require_permission
from .deps import get_db

router = APIRouter(prefix="/adi", tags=["adi"])


def _handle(exc: Exception) -> HTTPException:
    if isinstance(exc, (providers.ProviderNotFound, ai_servers.ServerNotFound)):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, (providers.ProviderConflict, ai_servers.ServerConflict)):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, ai_router.RouteUnavailable):
        status = 429 if exc.reason in ("plan_limit", "no_capacity", "cost_limit") else 503
        return HTTPException(status_code=status, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


# ---------------------------------------------------------------------------
# Providers
# ---------------------------------------------------------------------------


@router.get("/providers")
def list_providers(request: Request):
    workspace_id = require_permission(request, "platform.read")
    return {"providers": providers.list_providers(get_db(request), workspace_id)}


@router.post("/providers", status_code=201)
def create_provider(payload: ProviderCreate, request: Request):
    workspace_id = require_permission(request, "platform.write")
    try:
        return providers.create_provider(
            get_db(request), workspace_id, **payload.model_dump()
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.patch("/providers/{provider_id}")
def update_provider(provider_id: str, payload: ProviderUpdate, request: Request):
    workspace_id = require_permission(request, "platform.write")
    try:
        return providers.update_provider(
            get_db(request), workspace_id, provider_id, **payload.model_dump(exclude_none=True)
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.delete("/providers/{provider_id}")
def delete_provider(provider_id: str, request: Request):
    workspace_id = require_permission(request, "platform.write")
    try:
        return providers.delete_provider(get_db(request), workspace_id, provider_id)
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.post("/providers/{provider_id}/check")
def check_provider(provider_id: str, request: Request):
    workspace_id = require_permission(request, "platform.execute")
    session = get_auth_session(request)
    actor = (session or {}).get("user", {}).get("id")
    try:
        return providers.check_provider(
            get_db(request), workspace_id, provider_id, actor_user_id=actor
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


# ---------------------------------------------------------------------------
# Servers
# ---------------------------------------------------------------------------


@router.get("/servers")
def list_servers(request: Request):
    workspace_id = require_permission(request, "platform.read")
    return {
        "servers": ai_servers.list_servers(get_db(request), workspace_id),
        "capacity": ai_servers.capacity_snapshot(get_db(request), workspace_id),
    }


@router.post("/servers", status_code=201)
def register_server(payload: ServerCreate, request: Request):
    workspace_id = require_permission(request, "platform.write")
    try:
        return ai_servers.register_server(
            get_db(request), workspace_id, **payload.model_dump()
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.patch("/servers/{server_id}")
def update_server(server_id: str, payload: ServerUpdate, request: Request):
    workspace_id = require_permission(request, "platform.write")
    try:
        return ai_servers.update_server(
            get_db(request), workspace_id, server_id, **payload.model_dump(exclude_none=True)
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.delete("/servers/{server_id}")
def remove_server(server_id: str, request: Request):
    workspace_id = require_permission(request, "platform.write")
    try:
        return ai_servers.remove_server(get_db(request), workspace_id, server_id)
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.post("/servers/{server_id}/check")
def check_server(server_id: str, request: Request):
    workspace_id = require_permission(request, "platform.execute")
    try:
        return ai_servers.check_server_health(get_db(request), workspace_id, server_id)
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.get("/capacity")
def capacity(request: Request):
    workspace_id = require_permission(request, "platform.read")
    return ai_servers.capacity_snapshot(get_db(request), workspace_id)


# ---------------------------------------------------------------------------
# Routing and execution
# ---------------------------------------------------------------------------


@router.post("/route")
def route(payload: AiRouteRequest, request: Request):
    workspace_id = require_permission(request, "platform.read")
    try:
        return ai_router.decide(
            get_db(request), workspace_id, **payload.model_dump()
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.post("/chat")
def chat(payload: AiChatRequest, request: Request):
    workspace_id = require_permission(request, "platform.execute")
    session = get_auth_session(request)
    actor = (session or {}).get("user", {}).get("id") or "system"
    try:
        return ai_router.run_chat(
            get_db(request), workspace_id, **payload.model_dump(), actor=actor
        )
    except Exception as exc:  # noqa: BLE001
        raise _handle(exc) from exc


@router.get("/usage")
def usage(request: Request):
    workspace_id = require_permission(request, "platform.read")
    return ai_router.usage_summary(get_db(request), workspace_id)


@router.get("/recommendations")
def recommendations(request: Request):
    workspace_id = require_permission(request, "platform.read")
    return ai_router.routing_recommendations(get_db(request), workspace_id)


@router.get("/overview")
def overview(request: Request):
    workspace_id = get_workspace_id(request)
    db = get_db(request)
    return {
        "workspace_id": workspace_id,
        "providers": providers.list_providers(db, workspace_id),
        "servers": ai_servers.list_servers(db, workspace_id),
        "capacity": ai_servers.capacity_snapshot(db, workspace_id),
        "usage": ai_router.usage_summary(db, workspace_id),
    }


@router.get("/usage-events")
def usage_events(request: Request, limit: int = Query(default=100, ge=1, le=300)):
    workspace_id = require_permission(request, "platform.read")
    db = get_db(request)
    from ..database import fetch_all

    with db.session() as conn:
        rows = fetch_all(
            conn,
            "SELECT * FROM ai_usage WHERE workspace_id = ? ORDER BY created_at DESC LIMIT ?",
            (workspace_id, limit),
        )
    return {
        "events": [
            {
                "id": row["id"],
                "server_id": row.get("server_id"),
                "provider_kind": row.get("provider_kind"),
                "model": row.get("model"),
                "task_type": row.get("task_type"),
                "success": bool(row.get("success")),
                "latency_ms": row.get("latency_ms"),
                "error_class": row.get("error_class"),
                "prompt_tokens": row.get("prompt_tokens"),
                "completion_tokens": row.get("completion_tokens"),
                "cost_cents": row.get("cost_cents"),
                "created_at": row.get("created_at"),
            }
            for row in rows
        ]
    }
