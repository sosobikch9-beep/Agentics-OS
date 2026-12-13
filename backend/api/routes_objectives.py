"""Objective and CEO planning/report endpoints."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request

from ..database import fetch_all, fetch_one, utc_now
from ..models import ObjectiveCreate, PlanRequest, ReportRequest
from ..serializers import objective_public
from ..services.activity import log_activity
from ..services.planner import ObjectiveNotFound, PlanConflict, plan_objective
from ..services.reports import build_report
from ..tenancy import get_workspace_id, require_permission
from .deps import get_db, get_provider, get_runtime_settings

router = APIRouter(prefix="/objectives", tags=["objectives"])

OBJECTIVE_TASK_SELECT = """
    SELECT t.*, a.name AS agent_name, a.title AS agent_title, a.color AS agent_color,
           (SELECT ap.status FROM approvals ap
            WHERE ap.task_id = t.id AND ap.workspace_id = t.workspace_id
            ORDER BY ap.created_at DESC LIMIT 1) AS approval_status
    FROM tasks t LEFT JOIN agents a ON a.id = t.agent_id
    WHERE t.objective_id = ? AND t.workspace_id = ? ORDER BY t.position, t.created_at
"""


def _get_objective(db, objective_id: str, workspace_id: str) -> dict:
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM objectives WHERE id = ? AND workspace_id = ?",
            (objective_id, workspace_id),
        )
    if not row:
        raise HTTPException(status_code=404, detail="Objective not found.")
    return row


@router.get("")
def list_objectives(
    request: Request,
    status: Literal["new", "planned", "active", "reviewed"] | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
):
    db = get_db(request)
    workspace_id = get_workspace_id(request)
    sql = """
        SELECT o.*,
               COUNT(t.id) AS task_count,
               SUM(CASE WHEN t.status = 'completed' THEN 1 ELSE 0 END) AS completed_count
        FROM objectives o
        LEFT JOIN tasks t ON t.objective_id = o.id AND t.workspace_id = o.workspace_id
        WHERE o.workspace_id = ?
    """
    params: list = [workspace_id]
    if status:
        sql += " AND o.status = ?"
        params.append(status)
    sql += " GROUP BY o.id ORDER BY o.created_at DESC LIMIT ?"
    params.append(limit)
    with db.session() as conn:
        rows = fetch_all(conn, sql, tuple(params))
    return {"objectives": [objective_public(row) for row in rows], "total": len(rows)}


@router.post("", status_code=201)
def create_objective(payload: ObjectiveCreate, request: Request):
    db = get_db(request)
    workspace_id = require_permission(request, "objective.write")
    objective_id = uuid.uuid4().hex
    now = utc_now()
    with db.session() as conn:
        conn.execute(
            """
            INSERT INTO objectives (id, workspace_id, title, description, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'new', ?, ?)
            """,
            (objective_id, workspace_id, payload.title, payload.description, now, now),
        )
        log_activity(
            conn,
            "objective.created",
            f"New objective created: “{payload.title}”.",
            objective_id=objective_id,
            metadata={"title": payload.title},
            workspace_id=workspace_id,
        )
        row = fetch_one(
            conn,
            "SELECT * FROM objectives WHERE id = ? AND workspace_id = ?",
            (objective_id, workspace_id),
        )
    return objective_public(row)  # type: ignore[arg-type]


@router.get("/{objective_id}")
def objective_detail(objective_id: str, request: Request):
    db = get_db(request)
    workspace_id = get_workspace_id(request)
    with db.session() as conn:
        row = fetch_one(
            conn,
            "SELECT * FROM objectives WHERE id = ? AND workspace_id = ?",
            (objective_id, workspace_id),
        )
        if not row:
            raise HTTPException(status_code=404, detail="Objective not found.")
        tasks = fetch_all(conn, OBJECTIVE_TASK_SELECT, (objective_id, workspace_id))
    return objective_public(row, tasks)


@router.post("/{objective_id}/plan")
async def plan(objective_id: str, payload: PlanRequest, request: Request):
    db = get_db(request)
    workspace_id = require_permission(request, "objective.write")
    provider = get_provider(request)
    settings = get_runtime_settings(request)
    try:
        return await plan_objective(
            db,
            objective_id,
            provider,
            settings,
            use_ai=payload.use_ai,
            workspace_id=workspace_id,
        )
    except ObjectiveNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PlanConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{objective_id}/report")
async def report(objective_id: str, payload: ReportRequest, request: Request):
    db = get_db(request)
    workspace_id = require_permission(request, "report.generate")
    provider = get_provider(request)
    settings = get_runtime_settings(request)
    try:
        return await build_report(
            db,
            objective_id,
            provider,
            settings,
            use_ai=payload.use_ai,
            workspace_id=workspace_id,
        )
    except ObjectiveNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
