"""Task management and execution endpoints."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request

from ..agents.department_registry import department_for_agent
from ..database import fetch_all, fetch_one, utc_now
from ..models import TaskCreate, TaskUpdate
from ..serializers import task_public
from ..services.activity import log_activity
from ..services.executor import TaskConflict, TaskNotFound, execute_task
from ..services.planner import detect_external
from ..services.subscriptions import PlanLimitExceeded, check_limit, record_usage
from ..tenancy import get_workspace_id, require_permission
from .deps import get_db, get_provider, get_runtime_settings

router = APIRouter(prefix="/tasks", tags=["tasks"])

TASK_SELECT = """
    SELECT t.*, a.name AS agent_name, a.title AS agent_title, a.color AS agent_color,
           o.title AS objective_title,
           (SELECT ap.status FROM approvals ap
            WHERE ap.task_id = t.id AND ap.workspace_id = t.workspace_id
            ORDER BY ap.created_at DESC LIMIT 1) AS approval_status
    FROM tasks t
    LEFT JOIN agents a ON a.id = t.agent_id
    LEFT JOIN objectives o ON o.id = t.objective_id AND o.workspace_id = t.workspace_id
"""

TASK_STATUSES = ("pending", "running", "waiting_approval", "completed", "failed", "cancelled")


def _task_or_404(db, task_id: str, workspace_id: str) -> dict:
    with db.session() as conn:
        row = fetch_one(
            conn,
            TASK_SELECT + " WHERE t.id = ? AND t.workspace_id = ?",
            (task_id, workspace_id),
        )
    if not row:
        raise HTTPException(status_code=404, detail="Task not found.")
    return row


def _validate_agent(conn, agent_id: str) -> None:
    if not fetch_one(conn, "SELECT id FROM agents WHERE id = ?", (agent_id,)):
        raise HTTPException(status_code=422, detail=f"Unknown agent '{agent_id}'.")


@router.get("")
def list_tasks(
    request: Request,
    status: Literal["pending", "running", "waiting_approval", "completed", "failed", "cancelled"] | None = Query(default=None),
    agent_id: str | None = Query(default=None),
    objective_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=300),
    offset: int = Query(default=0, ge=0),
):
    db = get_db(request)
    workspace_id = get_workspace_id(request)
    where: list[str] = ["t.workspace_id = ?"]
    params: list = [workspace_id]
    if status:
        where.append("t.status = ?")
        params.append(status)
    if agent_id:
        where.append("t.agent_id = ?")
        params.append(agent_id)
    if objective_id:
        where.append("t.objective_id = ?")
        params.append(objective_id)
    sql = TASK_SELECT + " WHERE " + " AND ".join(where)
    sql += " ORDER BY t.created_at DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    with db.session() as conn:
        rows = fetch_all(conn, sql, tuple(params))
    return {"tasks": [task_public(row) for row in rows], "total": len(rows)}


@router.post("", status_code=201)
def create_task(payload: TaskCreate, request: Request):
    db = get_db(request)
    workspace_id = require_permission(request, "task.write")
    with db.session() as conn:
        _validate_agent(conn, payload.agent_id)
        if payload.objective_id and not fetch_one(
            conn,
            "SELECT id FROM objectives WHERE id = ? AND workspace_id = ?",
            (payload.objective_id, workspace_id),
        ):
            raise HTTPException(status_code=422, detail="Objective not found.")
        try:
            check_limit(conn, workspace_id, "tasks_month", 1)
        except PlanLimitExceeded as exc:
            raise HTTPException(status_code=402, detail=str(exc)) from exc
        external, term = detect_external(f"{payload.title} {payload.description}")
        requires_approval = payload.approval_required or external
        reason = payload.approval_reason
        if external and not reason:
            reason = f"Task text mentions an external action (“{term}”); human approval is required."
        department = department_for_agent(conn, payload.agent_id)
        department_id = department["id"] if department else None
        task_id = uuid.uuid4().hex
        now = utc_now()
        conn.execute(
            """
            INSERT INTO tasks
                (id, workspace_id, objective_id, title, description, agent_id, status, priority,
                 approval_required, approval_reason, position, department_id, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, 0, ?, ?, ?)
            """,
            (
                task_id,
                workspace_id,
                payload.objective_id,
                payload.title,
                payload.description,
                payload.agent_id,
                payload.priority,
                1 if requires_approval else 0,
                reason,
                department_id,
                now,
                now,
            ),
        )
        record_usage(conn, workspace_id, "tasks_month", 1, metadata={"task_id": task_id})
        log_activity(
            conn,
            "task.created",
            f"Task “{payload.title}” created for {payload.agent_id}.",
            agent_id=payload.agent_id,
            task_id=task_id,
            objective_id=payload.objective_id,
            metadata={"approval_required": requires_approval, "department_id": department_id},
            workspace_id=workspace_id,
        )
        row = fetch_one(
            conn,
            TASK_SELECT + " WHERE t.id = ? AND t.workspace_id = ?",
            (task_id, workspace_id),
        )
    return task_public(row)  # type: ignore[arg-type]


@router.get("/{task_id}")
def task_detail(task_id: str, request: Request):
    db = get_db(request)
    workspace_id = get_workspace_id(request)
    with db.session() as conn:
        row = fetch_one(
            conn,
            TASK_SELECT + " WHERE t.id = ? AND t.workspace_id = ?",
            (task_id, workspace_id),
        )
        if not row:
            raise HTTPException(status_code=404, detail="Task not found.")
        approvals = fetch_all(
            conn,
            "SELECT * FROM approvals WHERE task_id = ? AND workspace_id = ? ORDER BY created_at DESC",
            (task_id, workspace_id),
        )
    data = task_public(row)
    data["approvals"] = approvals
    return data


@router.patch("/{task_id}")
def update_task(task_id: str, payload: TaskUpdate, request: Request):
    db = get_db(request)
    workspace_id = require_permission(request, "task.write")
    updates = payload.model_dump(exclude_unset=True, exclude_none=True)
    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update.")

    with db.session() as conn:
        current = fetch_one(
            conn,
            "SELECT * FROM tasks WHERE id = ? AND workspace_id = ?",
            (task_id, workspace_id),
        )
        if not current:
            raise HTTPException(status_code=404, detail="Task not found.")
        if current["status"] in ("running", "completed"):
            raise HTTPException(status_code=409, detail=f"Tasks in status '{current['status']}' cannot be edited.")

        if "agent_id" in updates:
            _validate_agent(conn, updates["agent_id"])

        if updates.get("approval_required") is False and current["approval_required"]:
            raise HTTPException(
                status_code=409,
                detail="The approval requirement cannot be removed. Create a new task if the flag was incorrect.",
            )

        combined = f"{updates.get('title', current['title'])} {updates.get('description', current['description'])}"
        external, term = detect_external(combined)
        if external:
            updates["approval_required"] = True
            if not updates.get("approval_reason") and not current.get("approval_reason"):
                updates["approval_reason"] = f"Task text mentions an external action (“{term}”); human approval is required."
        elif updates.get("approval_required") is None:
            updates.pop("approval_required", None)

        updates["approval_required"] = 1 if updates.get("approval_required") else current["approval_required"]
        allowed = {"title", "description", "agent_id", "priority", "approval_required", "approval_reason"}
        updates = {key: value for key, value in updates.items() if key in allowed}
        if "agent_id" in updates:
            department = department_for_agent(conn, updates["agent_id"])
            updates["department_id"] = department["id"] if department else None
        updates["updated_at"] = utc_now()

        assignments = ", ".join(f"{key} = ?" for key in updates)
        conn.execute(
            f"UPDATE tasks SET {assignments} WHERE id = ? AND workspace_id = ?",
            (*updates.values(), task_id, workspace_id),
        )
        log_activity(
            conn,
            "task.updated",
            f"Task “{current['title']}” was updated.",
            agent_id=updates.get("agent_id", current.get("agent_id")),
            task_id=task_id,
            objective_id=current.get("objective_id"),
            metadata={"fields": sorted(updates.keys())},
            workspace_id=workspace_id,
        )
        row = fetch_one(
            conn,
            TASK_SELECT + " WHERE t.id = ? AND t.workspace_id = ?",
            (task_id, workspace_id),
        )
    return task_public(row)  # type: ignore[arg-type]


@router.delete("/{task_id}")
def delete_task(task_id: str, request: Request):
    db = get_db(request)
    workspace_id = require_permission(request, "task.write")
    with db.session() as conn:
        current = fetch_one(
            conn,
            "SELECT * FROM tasks WHERE id = ? AND workspace_id = ?",
            (task_id, workspace_id),
        )
        if not current:
            raise HTTPException(status_code=404, detail="Task not found.")
        if current["status"] == "running":
            raise HTTPException(status_code=409, detail="A running task cannot be deleted.")
        conn.execute("DELETE FROM tasks WHERE id = ? AND workspace_id = ?", (task_id, workspace_id))
        log_activity(
            conn,
            "task.deleted",
            f"Task “{current['title']}” was deleted.",
            agent_id=current.get("agent_id"),
            task_id=None,
            objective_id=current.get("objective_id"),
            workspace_id=workspace_id,
        )
    return {"deleted": True, "id": task_id}


@router.post("/{task_id}/execute")
async def run_task(task_id: str, request: Request):
    db = get_db(request)
    workspace_id = require_permission(request, "task.execute")
    provider = get_provider(request)
    settings = get_runtime_settings(request)
    try:
        return await execute_task(
            db,
            task_id,
            provider,
            settings,
            workspace_id=workspace_id,
        )
    except TaskNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TaskConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{task_id}/cancel")
def cancel_task(task_id: str, request: Request):
    db = get_db(request)
    workspace_id = require_permission(request, "task.write")
    with db.session() as conn:
        current = fetch_one(
            conn,
            "SELECT * FROM tasks WHERE id = ? AND workspace_id = ?",
            (task_id, workspace_id),
        )
        if not current:
            raise HTTPException(status_code=404, detail="Task not found.")
        if current["status"] not in ("pending", "waiting_approval", "failed"):
            raise HTTPException(status_code=409, detail=f"Task cannot be cancelled from status '{current['status']}'.")
        now = utc_now()
        conn.execute(
            "UPDATE tasks SET status = 'cancelled', updated_at = ? WHERE id = ? AND workspace_id = ?",
            (now, task_id, workspace_id),
        )
        conn.execute(
            """
            UPDATE approvals
            SET status = 'rejected', decided_by = 'human', decision_note = 'Task cancelled by human.',
                decided_at = ?
            WHERE task_id = ? AND workspace_id = ? AND status = 'pending'
            """,
            (now, task_id, workspace_id),
        )
        log_activity(
            conn,
            "task.cancelled",
            f"Task “{current['title']}” was cancelled by a human.",
            agent_id=current.get("agent_id"),
            task_id=task_id,
            objective_id=current.get("objective_id"),
            workspace_id=workspace_id,
        )
        row = fetch_one(
            conn,
            TASK_SELECT + " WHERE t.id = ? AND t.workspace_id = ?",
            (task_id, workspace_id),
        )
    return task_public(row)  # type: ignore[arg-type]
