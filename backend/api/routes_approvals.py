"""Human approval endpoints."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request

from ..database import fetch_all
from ..models import ApprovalDecision
from ..serializers import approval_public
from ..services.approvals import ApprovalConflict, ApprovalNotFound, decide_approval
from ..tenancy import get_workspace_id, require_permission
from .deps import get_db

router = APIRouter(prefix="/approvals", tags=["approvals"])

APPROVAL_SELECT = """
    SELECT ap.*, t.title AS task_title, t.agent_id, t.objective_id, t.status AS task_status
    FROM approvals ap JOIN tasks t ON t.id = ap.task_id AND t.workspace_id = ap.workspace_id
"""


@router.get("")
def list_approvals(
    request: Request,
    status: Literal["pending", "approved", "rejected"] | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=300),
):
    db = get_db(request)
    workspace_id = get_workspace_id(request)
    sql = APPROVAL_SELECT + " WHERE ap.workspace_id = ?"
    params: list = [workspace_id]
    if status:
        sql += " AND ap.status = ?"
        params.append(status)
    sql += " ORDER BY ap.created_at DESC LIMIT ?"
    params.append(limit)
    with db.session() as conn:
        rows = fetch_all(conn, sql, tuple(params))
    return {"approvals": [approval_public(row) for row in rows], "total": len(rows)}


@router.post("/{approval_id}/decision")
def decision(approval_id: str, payload: ApprovalDecision, request: Request):
    db = get_db(request)
    workspace_id = require_permission(request, "approval.decide")
    try:
        return decide_approval(
            db,
            approval_id,
            payload.decision,
            payload.note,
            workspace_id=workspace_id,
        )
    except ApprovalNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ApprovalConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
