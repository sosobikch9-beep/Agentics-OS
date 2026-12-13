"""Command Center read APIs (Phase 8).

These endpoints expose workspace-scoped, derived views over records that
already exist: client identities, global search and the notification feed.
They are additive; no existing route is replaced. All reads require a role
permission and are always filtered by the caller's workspace.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from ..services.clients import get_client, list_clients, search_workspace
from ..services.command_center import build_notifications, build_recent_activity
from ..tenancy import require_permission
from .deps import get_db

router = APIRouter(tags=["command-center"])


@router.get("/clients")
def clients(
    request: Request,
    q: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=100, ge=1, le=300),
):
    workspace_id = require_permission(request, "lead.read")
    return list_clients(get_db(request), workspace_id, q=q, limit=limit)


@router.get("/clients/{key}")
def client_detail(key: str, request: Request):
    workspace_id = require_permission(request, "lead.read")
    client = get_client(get_db(request), workspace_id, key)
    if not client:
        raise HTTPException(status_code=404, detail="Client not found.")
    return client


@router.get("/search")
def search(
    request: Request,
    q: str = Query(default="", max_length=120),
):
    workspace_id = require_permission(request, "lead.read")
    return search_workspace(get_db(request), workspace_id, q)


@router.get("/notifications")
def notifications(
    request: Request,
    limit: int = Query(default=24, ge=1, le=100),
):
    workspace_id = require_permission(request, "activity.read")
    return build_notifications(get_db(request), workspace_id, limit=limit)


@router.get("/command-center/activity")
def recent_activity(
    request: Request,
    limit: int = Query(default=12, ge=1, le=50),
):
    workspace_id = require_permission(request, "activity.read")
    return {"activity": build_recent_activity(get_db(request), workspace_id, limit=limit)}
