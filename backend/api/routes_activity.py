"""Company activity feed."""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from ..database import fetch_all
from ..serializers import activity_public
from ..tenancy import get_workspace_id
from .deps import get_db

router = APIRouter(prefix="/activity", tags=["activity"])


@router.get("")
def activity(
    request: Request,
    limit: int = Query(default=50, ge=1, le=300),
    offset: int = Query(default=0, ge=0),
    type: str | None = Query(default=None, max_length=60),
    objective_id: str | None = Query(default=None, max_length=40),
):
    db = get_db(request)
    workspace_id = get_workspace_id(request)
    where: list[str] = ["ac.workspace_id = ?"]
    params: list = [workspace_id]
    if type:
        where.append("ac.type = ?")
        params.append(type)
    if objective_id:
        where.append("ac.objective_id = ?")
        params.append(objective_id)
    sql = """
        SELECT ac.*, a.name AS agent_name, a.color AS agent_color
        FROM activities ac LEFT JOIN agents a ON a.id = ac.agent_id
        WHERE """ + " AND ".join(where)
    sql += " ORDER BY ac.id DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    with db.session() as conn:
        rows = fetch_all(conn, sql, tuple(params))
    return {"activities": [activity_public(row) for row in rows], "total": len(rows)}
