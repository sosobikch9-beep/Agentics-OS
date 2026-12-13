"""Agent directory endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from ..agents.registry import list_agents
from ..database import fetch_all, fetch_one
from ..serializers import agent_public, task_public
from ..tenancy import get_workspace_id
from .deps import get_db

router = APIRouter(prefix="/agents", tags=["agents"])


@router.get("")
def agents(request: Request):
    db = get_db(request)
    workspace_id = get_workspace_id(request)
    with db.session() as conn:
        rows = list_agents(conn, workspace_id)
    return {"agents": [agent_public(row) for row in rows], "total": len(rows)}


@router.get("/{agent_id}")
def agent_detail(agent_id: str, request: Request):
    db = get_db(request)
    workspace_id = get_workspace_id(request)
    with db.session() as conn:
        row = fetch_one(conn, "SELECT * FROM agents WHERE id = ?", (agent_id,))
        if not row:
            raise HTTPException(status_code=404, detail="Agent not found.")
        tasks = fetch_all(
            conn,
            """
            SELECT t.*, a.name AS agent_name, a.title AS agent_title, a.color AS agent_color,
                   o.title AS objective_title
            FROM tasks t
            LEFT JOIN agents a ON a.id = t.agent_id
            LEFT JOIN objectives o ON o.id = t.objective_id AND o.workspace_id = t.workspace_id
            WHERE t.agent_id = ? AND t.workspace_id = ?
            ORDER BY t.created_at DESC LIMIT 25
            """,
            (agent_id, workspace_id),
        )
        counts = fetch_one(
            conn,
            """
            SELECT COUNT(*) AS total,
                   SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS completed,
                   SUM(CASE WHEN status IN ('pending','running','waiting_approval') THEN 1 ELSE 0 END) AS active
            FROM tasks WHERE agent_id = ? AND workspace_id = ?
            """,
            (agent_id, workspace_id),
        )
    data = agent_public(row)
    data["stats"] = {
        "total": counts["total"] if counts else 0,
        "completed": (counts["completed"] or 0) if counts else 0,
        "active": (counts["active"] or 0) if counts else 0,
    }
    data["recent_tasks"] = [task_public(task) for task in tasks]
    return data
