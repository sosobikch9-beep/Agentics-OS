"""Dashboard overview aggregation."""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from ..agents.registry import list_agents
from ..config import get_config
from ..database import fetch_all, fetch_one
from ..serializers import activity_public, agent_public, approval_public, objective_public
from ..services.command_center import build_command_center, build_platform_overview
from ..services.settings import get_settings
from ..services.subscriptions import PlanNotFound, usage_summary
from ..tenancy import get_workspace_id, require_permission
from .deps import get_db

router = APIRouter(tags=["overview"])

STATUSES = ("pending", "running", "waiting_approval", "completed", "failed", "cancelled")


@router.get("/overview")
def overview(request: Request, window: int = Query(default=30, ge=7, le=90)):
    db = get_db(request)
    config = get_config()
    workspace_id = get_workspace_id(request)
    with db.session() as conn:
        settings = get_settings(conn, workspace_id)
        task_rows = fetch_all(
            conn,
            "SELECT status, COUNT(*) AS count FROM tasks WHERE workspace_id = ? GROUP BY status",
            (workspace_id,),
        )
        counts = {row["status"]: row["count"] for row in task_rows}
        task_status = {status: int(counts.get(status, 0)) for status in STATUSES}
        total_tasks = sum(task_status.values())

        objectives = fetch_one(
            conn,
            "SELECT COUNT(*) AS c FROM objectives WHERE workspace_id = ?",
            (workspace_id,),
        )
        reviewed = fetch_one(
            conn,
            "SELECT COUNT(*) AS c FROM objectives WHERE workspace_id = ? AND status = 'reviewed'",
            (workspace_id,),
        )
        pending_approvals = fetch_one(
            conn,
            "SELECT COUNT(*) AS c FROM approvals WHERE workspace_id = ? AND status = 'pending'",
            (workspace_id,),
        )
        memories = fetch_one(
            conn,
            "SELECT COUNT(*) AS c FROM memories WHERE workspace_id = ?",
            (workspace_id,),
        )
        leads = fetch_one(
            conn,
            "SELECT COUNT(*) AS c FROM leads WHERE workspace_id = ?",
            (workspace_id,),
        )
        campaigns = fetch_one(
            conn,
            "SELECT COUNT(*) AS c FROM campaigns WHERE workspace_id = ?",
            (workspace_id,),
        )
        projects = fetch_one(
            conn,
            "SELECT COUNT(*) AS c FROM projects WHERE workspace_id = ?",
            (workspace_id,),
        )
        departments = fetch_one(conn, "SELECT COUNT(*) AS c FROM departments")
        agents = list_agents(conn, workspace_id)

        recent_activity = fetch_all(
            conn,
            """
            SELECT ac.*, a.name AS agent_name, a.color AS agent_color
            FROM activities ac LEFT JOIN agents a ON a.id = ac.agent_id
            WHERE ac.workspace_id = ?
            ORDER BY ac.id DESC LIMIT 8
            """,
            (workspace_id,),
        )
        approval_rows = fetch_all(
            conn,
            """
            SELECT ap.*, t.title AS task_title, t.agent_id, t.objective_id, t.status AS task_status
            FROM approvals ap JOIN tasks t ON t.id = ap.task_id AND t.workspace_id = ap.workspace_id
            WHERE ap.status = 'pending' AND ap.workspace_id = ?
            ORDER BY ap.created_at ASC LIMIT 5
            """,
            (workspace_id,),
        )
        objective_rows = fetch_all(
            conn,
            """
            SELECT o.*, COUNT(t.id) AS task_count,
                   SUM(CASE WHEN t.status = 'completed' THEN 1 ELSE 0 END) AS completed_count
            FROM objectives o
            LEFT JOIN tasks t ON t.objective_id = o.id AND t.workspace_id = o.workspace_id
            WHERE o.workspace_id = ?
            GROUP BY o.id ORDER BY o.created_at DESC LIMIT 5
            """,
            (workspace_id,),
        )
        lead_stage_rows = fetch_all(
            conn,
            "SELECT stage, COUNT(*) AS count FROM leads WHERE workspace_id = ? GROUP BY stage",
            (workspace_id,),
        )
        try:
            usage = usage_summary(conn, workspace_id)
        except PlanNotFound:
            usage = None

    agent_load = [
        {
            "id": row["id"],
            "name": row["name"],
            "title": row["title"],
            "color": row["color"],
            "task_count": row.get("task_count") or 0,
            "completed_count": row.get("completed_count") or 0,
            "active_count": row.get("active_count") or 0,
        }
        for row in agents
    ]

    command_center = build_command_center(db, workspace_id, window)

    return {
        "company": {
            "name": settings.get("company_name", config.company_name),
            "version": config.version,
            "provider": settings.get("llm_provider"),
            "model": settings.get("model"),
            "workspace_id": workspace_id,
        },
        "stats": {
            "agents": len(agents),
            "departments": int((departments or {}).get("c") or 0),
            "objectives": objectives["c"] if objectives else 0,
            "reviewed_objectives": reviewed["c"] if reviewed else 0,
            "tasks": total_tasks,
            "completed_tasks": task_status["completed"],
            "pending_approvals": pending_approvals["c"] if pending_approvals else 0,
            "memories": memories["c"] if memories else 0,
            "leads": leads["c"] if leads else 0,
            "campaigns": campaigns["c"] if campaigns else 0,
            "projects": projects["c"] if projects else 0,
        },
        "task_status": task_status,
        "lead_stages": {row["stage"]: int(row["count"]) for row in lead_stage_rows},
        "usage": usage,
        "recent_activity": [activity_public(row) for row in recent_activity],
        "pending_approvals": [approval_public(row) for row in approval_rows],
        "recent_objectives": [objective_public(row) for row in objective_rows],
        "agent_load": agent_load,
        "command_center": command_center,
    }


@router.get("/platform/overview")
def platform_overview(request: Request):
    workspace_id = require_permission(request, "platform.read")
    return build_platform_overview(get_db(request), workspace_id)
